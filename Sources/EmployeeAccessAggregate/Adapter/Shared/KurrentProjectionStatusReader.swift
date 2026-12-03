import Foundation
import KurrentDB

/// `ProjectionStatusReader` 的 KurrentDB 實作：projections gRPC 的 Statistics（`/projection/<name>/statistics` 同一份）。
/// 每次呼叫都問 KurrentDB，不快取（要快取用 `CachingProjectionStatusReader` 包起來）。
package struct KurrentProjectionStatusReader: ProjectionStatusReader {
    private let kdbClient: KurrentDBClient

    package init(kdbClient: KurrentDBClient) {
        self.kdbClient = kdbClient
    }

    package func status(ofProjection name: String) async throws -> ProjectionStatus? {
        do {
            guard let detail = try await kdbClient.projections(name: name).detail() else {
                return nil
            }
            return ProjectionStatus(
                isRunning: Self.isRunning(status: detail.status.rawValue),
                progress: detail.progress,
                status: detail.status.rawValue
            )
        } catch {
            // 投影不存在時，swift-kurrentdb 把 Statistics 的 notFound 包成 internalClientError（從錯誤型別看不出是不存在），
            // 改列出全部投影確認：清單裡沒有＝不存在；清單裡有＝這次查詢本身失敗，照原樣丟。
            let projections = try await kdbClient.projections(of: AnyProjectionsTarget()).list()
            guard projections.contains(where: { $0.name == name }) else {
                return nil
            }
            throw error
        }
    }

    /// KurrentDB 的狀態字串可能是幾個狀態用 `/` 串起來（例如刪除 Faulted 的投影時是 `Deleting/Faulted`）。
    /// 每一段都是 Running 才算在跑：swift-kurrentdb 的 `Projection.Status.names` 會丟掉不認得的段落（Deleting 就不認得），
    /// 所以不用它判斷，直接看原始字串。
    package static func isRunning(status rawValue: String) -> Bool {
        let components = rawValue.split(separator: "/").map { $0.trimmingCharacters(in: .whitespaces) }
        return !components.isEmpty && components.allSatisfy { $0 == "Running" }
    }
}
