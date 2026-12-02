import Testing
import Foundation
import Synchronization
import EmployeeAccessAggregate

// 投影狀態的讀取：KurrentDB 狀態字串怎麼算「在跑」、短暫快取（CachingProjectionStatusReader）。不需要 KurrentDB。
// 反查（GetPermissionGrantScopeHoldersApplicationService）每次請求都靠這兩個判斷投影能不能信。

/// 可以手動往前撥的時鐘（測 `CachingProjectionStatusReader` 的到期，不靠 sleep）。
final class ManualClock: Sendable {
    private let current = Mutex(ContinuousClock.now)

    func now() -> ContinuousClock.Instant { current.withLock { $0 } }
    func advance(by duration: Duration) { current.withLock { $0 = $0.advanced(by: duration) } }
}

@Suite struct ProjectionStatusReaderTests {
    private let name = GetPermissionGrantScopeHoldersApplicationService.projectionName

    private func caching(_ upstream: StubProjectionStatusReader, _ clock: ManualClock) -> CachingProjectionStatusReader {
        CachingProjectionStatusReader(upstream: upstream, timeToLive: .seconds(5), now: { clock.now() })
    }

    // MARK: - 在跑＝狀態字串每一段都是 Running

    @Test func kurrent_status_is_running_only_when_every_component_is_running() {
        #expect(KurrentProjectionStatusReader.isRunning(status: "Running"))
        let notRunning = [
            "Stopped", "Faulted", "Faulted (Enabled)", "Deleting/Faulted", "Deleting/Stopped", "Running/Deleting",
            "Stopping", "Aborted/Stopped", "LoadStateRequested", "Preparing", "Initial", "Completed/Stopped", "",
        ]
        for status in notRunning {
            #expect(!KurrentProjectionStatusReader.isRunning(status: status), "\(status)")
        }
    }

    // MARK: - 快取

    @Test func caching_reader_reuses_status_within_ttl_and_rereads_after_expiry() async throws {
        let clock = ManualClock()
        let upstream = StubProjectionStatusReader.caughtUp
        let reader = caching(upstream, clock)

        #expect(try await reader.status(ofProjection: name) == .caughtUp)
        clock.advance(by: .milliseconds(4_999))
        #expect(try await reader.status(ofProjection: name) == .caughtUp)
        #expect(await upstream.queried == [name])

        // 到期（滿 5 秒）重新查，查到的新狀態從這時候起算
        await upstream.respond(with: .faulted)
        clock.advance(by: .milliseconds(1))
        #expect(try await reader.status(ofProjection: name) == .faulted)
        #expect(await upstream.queried == [name, name])
        clock.advance(by: .seconds(1))
        #expect(try await reader.status(ofProjection: name) == .faulted)
        #expect(await upstream.queried == [name, name])
    }

    @Test func caching_reader_hit_skips_upstream_for_require_running() async throws {
        let clock = ManualClock()
        let upstream = StubProjectionStatusReader.catchingUp
        let reader = caching(upstream, clock)
        for _ in 0..<3 {
            try await reader.requireRunning(projection: name)
        }
        #expect(await upstream.queried == [name])

        // 快取期間投影停掉：最多一個 TTL 內還當成在跑（取捨），到期後 503
        await upstream.respond(with: .stopped)
        try await reader.requireRunning(projection: name)
        clock.advance(by: .seconds(5))
        let error = await #expect(throws: ProjectionNotReadyError.self) {
            try await reader.requireRunning(projection: name)
        }
        #expect(error == .notRunning(projection: name, status: "Stopped"))
        #expect(await upstream.queried == [name, name])
    }

    @Test func caching_reader_does_not_cache_failures() async throws {
        let clock = ManualClock()
        let upstream = StubProjectionStatusReader.unreachable
        let reader = caching(upstream, clock)

        await #expect(throws: StubProjectionStatusReader.QueryFailed.self) {
            try await reader.status(ofProjection: name)
        }
        await #expect(throws: StubProjectionStatusReader.QueryFailed.self) {
            try await reader.status(ofProjection: name)
        }
        #expect(await upstream.queried == [name, name])

        // 時間沒動，查詢恢復就馬上用新的結果，之後才快取
        await upstream.respond(with: .caughtUp)
        #expect(try await reader.status(ofProjection: name) == .caughtUp)
        #expect(try await reader.status(ofProjection: name) == .caughtUp)
        #expect(await upstream.queried == [name, name, name])
    }

    @Test func caching_reader_does_not_serve_expired_entry_when_reread_fails() async throws {
        let clock = ManualClock()
        let upstream = StubProjectionStatusReader.caughtUp
        let reader = caching(upstream, clock)
        #expect(try await reader.status(ofProjection: name) == .caughtUp)

        await upstream.respond(with: nil, failure: StubProjectionStatusReader.QueryFailed())
        clock.advance(by: .seconds(6))
        await #expect(throws: StubProjectionStatusReader.QueryFailed.self) {
            try await reader.status(ofProjection: name)
        }
        #expect(await upstream.queried == [name, name])
    }

    @Test func caching_reader_caches_missing_projection_and_keys_by_name() async throws {
        let clock = ManualClock()
        let upstream = StubProjectionStatusReader.missing
        let reader = caching(upstream, clock)

        // 投影不存在（nil）是讀成功的結果，一樣快取
        #expect(try await reader.status(ofProjection: name) == nil)
        #expect(try await reader.status(ofProjection: name) == nil)
        #expect(await upstream.queried == [name])

        // 不同的投影各自快取
        let other = "IAM_SomeOtherProjection"
        #expect(try await reader.status(ofProjection: other) == nil)
        #expect(try await reader.status(ofProjection: other) == nil)
        #expect(await upstream.queried == [name, other])
    }
}
