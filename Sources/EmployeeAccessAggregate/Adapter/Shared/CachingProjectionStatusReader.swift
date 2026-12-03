import Foundation

/// 投影狀態的短暫快取：同一個投影的狀態在 `timeToLive` 內重複使用，不再問一次。
///
/// 反查（`GetPermissionGrantScopeHoldersApplicationService`）每次請求都要確認投影在跑；KurrentDB 的 client 每次查詢都開新連線，
/// 不快取的話每次請求多一趟。一個 process 共用一份（`ApiHandler` 建一次，跨請求共用）。
/// - 只快取讀成功的結果，包含「投影不存在」（nil）；查詢失敗不快取、照原樣丟，下一次請求重新查。
/// - 代價：投影停掉、Faulted 之後，最多 `timeToLive` 內還會當成在跑；建好、啟用之後，最多 `timeToLive` 內還會回 503。
/// - 同一個投影同時有幾個請求都沒命中時，各自去查（不合併）；最後讀完的那次留在快取裡。
package actor CachingProjectionStatusReader: ProjectionStatusReader {
    /// 預設快取 5 秒：投影出問題時最多多回 5 秒的舊名單，跟讀模型本身最終一致的延遲同一個量級。
    package static let defaultTimeToLive: Duration = .seconds(5)

    private struct Entry {
        let status: ProjectionStatus?
        /// 開始查詢的時間（不是查完的時間）：快取的年齡寧可算多、不算少。
        let readAt: ContinuousClock.Instant
    }

    private let upstream: any ProjectionStatusReader
    private let timeToLive: Duration
    private let now: @Sendable () -> ContinuousClock.Instant
    private var entries: [String: Entry] = [:]

    /// - Parameters:
    ///   - upstream: 真正去查的實作（生產是 `KurrentProjectionStatusReader`）。
    ///   - timeToLive: 讀成功的結果用多久。
    ///   - now: 目前時間；測試可注入可控制的時鐘。
    package init(
        upstream: any ProjectionStatusReader,
        timeToLive: Duration = CachingProjectionStatusReader.defaultTimeToLive,
        now: @escaping @Sendable () -> ContinuousClock.Instant = { ContinuousClock.now }
    ) {
        self.upstream = upstream
        self.timeToLive = timeToLive
        self.now = now
    }

    package func status(ofProjection name: String) async throws -> ProjectionStatus? {
        let requestedAt = now()
        if let entry = entries[name], entry.readAt.duration(to: requestedAt) < timeToLive {
            return entry.status
        }
        let status = try await upstream.status(ofProjection: name)
        entries[name] = Entry(status: status, readAt: requestedAt)
        return status
    }
}
