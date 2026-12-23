import WebKit

/// The one in-memory store of the app's web sheets that sign in or carry the
/// sign-in: Sign in with X (`WebLoginView`), Connect X and the X bookmarks
/// connect (`CookieWebFlowSheet`), and the signed-in pages (Admin, "Open on the
/// web", `WebPresentationView`), whose web pages can start Connect X too.
///
/// Made once per run of the app. With a new store per sheet, X's own login did
/// not finish the second time in a run (X came back to its login page): Sign in
/// with X after a Logout (PR 881), and Connect X after Disconnect X (Peter,
/// 2026-12-11). So every sheet uses this store, and Sign in with X and Connect X
/// share it rather than each making a store of its own.
///
/// Emptied before each sheet loads its first page (`prepare`), so nothing of
/// one attempt reaches the next: no X login (a second Connect X shows X's login
/// afresh) and no other account's Loore session. A sign-out empties it too
/// (`empty`). It is not emptied when a sheet closes: a removal started then
/// could run into the next sheet's first page.
///
/// One store is enough because the app shows one of these sheets at a time:
/// Sign in with X only while signed out, the others only while signed in, each
/// as a sheet over the whole screen that opened it.
@MainActor
enum WebSheetStore {
    static let shared = WKWebsiteDataStore.nonPersistent()

    /// A web view configuration on the shared store.
    static func configuration() -> WKWebViewConfiguration {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = shared
        return configuration
    }

    /// Empties the store, then puts `cookies` in it (the app's sign-in for a
    /// signed-in sheet, none for Sign in with X); `ready` runs on the main
    /// queue when both are done, and loads the sheet's first page.
    static func prepare(cookies: [HTTPCookie], ready: @escaping () -> Void) {
        let store = shared
        store.removeData(ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(), modifiedSince: .distantPast) {
            let cookieStore = store.httpCookieStore
            let group = DispatchGroup()
            for cookie in cookies {
                group.enter()
                cookieStore.setCookie(cookie) { group.leave() }
            }
            group.notify(queue: .main, execute: ready)
        }
    }

    /// Empties the store, at a sign-out.
    static func empty() async {
        await shared.removeData(ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(), modifiedSince: .distantPast)
    }
}
