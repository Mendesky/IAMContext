import Foundation
import KurrentDB

/// `ProjectionStatusReader` 的 KurrentDB 實作：projections gRPC 的 Statistics（`/projection/<name>/statistics` 同一份）。
/// 每次呼叫都問 KurrentDB，不快取。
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
            let names = detail.status.names
            return ProjectionStatus(
                isRunning: names.contains(.running) && !names.contains(.faulted) && !names.contains(.faultedEnabled),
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
}
