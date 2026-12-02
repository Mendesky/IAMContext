import Foundation

/// 投影目前的狀態（只取判斷「讀模型能不能信」要用的欄位）。
package struct ProjectionStatus: Sendable, Equatable {
    /// 正在跑：KurrentDB 的狀態剛好是 Running。Stopped、Faulted、Faulted (Enabled)、刪除中（Deleting/…）、
    /// 啟動或停止的過渡狀態，以及 Running 跟其他狀態並列的，都不算。
    package let isRunning: Bool
    /// 讀到來源的百分比（0～100）。追上＝100；剛啟動還沒讀過時是 -1。
    package let progress: Float
    /// KurrentDB 回的原始狀態字串（例如 Running、Stopped、Faulted），只用來寫錯誤訊息。
    package let status: String

    package init(isRunning: Bool, progress: Float, status: String) {
        self.isRunning = isRunning
        self.progress = progress
        self.status = status
    }
}

/// 讀不到「這個投影存在、在跑（、已追上）」時丟的錯。HTTP 層落到通用的 503（同 `ProjectionReadInconsistency`）：
/// 不是「沒有資料」，是讀模型現在不能信。
package enum ProjectionNotReadyError: Error, Equatable {
    /// 投影不存在（還沒建、被刪掉）。
    case missing(projection: String)
    /// 投影存在但沒在跑（停用、Faulted、刪除中等）。
    case notRunning(projection: String, status: String)
    /// 投影在跑但還沒追上來源（progress 不到 100）。
    case catchingUp(projection: String, progress: Float)
}

/// 查投影狀態的出埠。生產實作 `KurrentProjectionStatusReader`（KurrentDB projections gRPC 的 Statistics），
/// 外面包一層 `CachingProjectionStatusReader` 短暫快取；測試可注入假的狀態。
package protocol ProjectionStatusReader: Sendable {
    /// 投影不存在回 nil；查詢本身失敗（連線、權限等）丟錯。
    func status(ofProjection name: String) async throws -> ProjectionStatus?
}

extension ProjectionStatusReader {
    /// 投影存在、在跑才回傳它的狀態；否則丟 `ProjectionNotReadyError`（查詢失敗則照原樣丟錯）。不看 progress。
    /// 用在「讀模型的 stream 存在」時：投影停掉、Faulted 之後 stream 停在那一刻，不能當成現在的資料。
    @discardableResult
    package func requireRunning(projection name: String) async throws -> ProjectionStatus {
        guard let status = try await status(ofProjection: name) else {
            throw ProjectionNotReadyError.missing(projection: name)
        }
        guard status.isRunning else {
            throw ProjectionNotReadyError.notRunning(projection: name, status: status.status)
        }
        return status
    }

    /// 投影存在、在跑、已追上（progress 100）才正常結束；否則丟 `ProjectionNotReadyError`（查詢失敗則照原樣丟錯）。
    /// 用在「讀模型的 stream 不存在」時：只有投影確定已追上，stream 不存在才代表「沒有資料」。
    package func requireCaughtUp(projection name: String) async throws {
        let status = try await requireRunning(projection: name)
        guard status.progress >= 100 else {
            throw ProjectionNotReadyError.catchingUp(projection: name, progress: status.progress)
        }
    }
}
