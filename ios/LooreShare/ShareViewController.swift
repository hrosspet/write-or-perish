import SwiftUI
import UIKit

/// "Loore" in the share sheet (A.171): saves the shared link (or, from Safari,
/// the page as the person sees it) to References with the token the app left
/// in the shared Keychain group, and says how it went in one small sheet.
/// Nothing to type: a save closes the sheet by itself.
final class ShareViewController: UIViewController {
    private let model = ShareSheetModel()
    private var finished = false

    /// How long "Saved to References" shows before the sheet closes.
    static let savedLinger: Duration = .milliseconds(1400)

    override func viewDidLoad() {
        super.viewDidLoad()
        ShareFonts.register()
        let sheet = ShareSheetView(model: model,
                                   close: { [weak self] in self?.finish() },
                                   openLoore: { [weak self] in self?.openLoore() })
        let host = UIHostingController(rootView: sheet)
        addChild(host)
        host.view.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(host.view)
        NSLayoutConstraint.activate([
            host.view.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            host.view.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            host.view.topAnchor.constraint(equalTo: view.topAnchor),
            host.view.bottomAnchor.constraint(equalTo: view.bottomAnchor),
        ])
        host.didMove(toParent: self)

        let items = (extensionContext?.inputItems as? [NSExtensionItem]) ?? []
        Task { @MainActor in
            await model.run(items: items)
            if model.outcome?.isSaved == true {
                try? await Task.sleep(for: Self.savedLinger)
                finish()
            }
        }
    }

    private func finish() {
        guard !finished else { return }
        finished = true
        extensionContext?.completeRequest(returningItems: nil)
    }

    /// Opens the app (its `loore://` address), where signing in brings the
    /// share sheet a new token, then closes the sheet. An extension has no
    /// `UIApplication.shared`; the application is found up the responder chain.
    private func openLoore() {
        if let url = URL(string: "loore://") {
            var responder: UIResponder? = self
            while let current = responder {
                if let application = current as? UIApplication {
                    application.open(url, options: [:], completionHandler: nil)
                    break
                }
                responder = current.next
            }
        }
        finish()
    }
}

/// The sheet's state: saving, then the outcome.
@MainActor
@Observable
final class ShareSheetModel {
    private(set) var outcome: ShareOutcome?
    /// The shared link's site, shown while saving and after.
    private(set) var site: String?

    private let sender = ShareSender(storage: ShareKeychain())

    func run(items: [NSExtensionItem]) async {
        guard let credential = sender.usableCredential() else {
            outcome = .signedOut
            return
        }
        let input = await ShareInputReader.read(items)
        site = input.link?.host.map { $0.hasPrefix("www.") ? String($0.dropFirst(4)) : $0 }
        outcome = await sender.save(input, with: credential)
    }
}
