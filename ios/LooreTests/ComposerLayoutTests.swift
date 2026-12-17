import XCTest
import SwiftUI
import UIKit
@testable import Loore

/// The writing form with a long text while it has focus (the report of
/// 2026-12-17, on a phone the size of an iPhone 11: in Text mode the text was
/// cut off through a line with empty box still below it, and the box's bottom
/// ran under the pinned Send row). Causes and rules: PinnedFormActions.swift.
///
/// Each screen is drawn in a window the size of the simulator's screen, the
/// text focused with its caret at the end. The simulator shows its keyboard
/// when no hardware keyboard is connected; what is checked holds with or
/// without it. With `TEST_RUNNER_LOORE_SNAPSHOT_DIR` set the screens are also
/// written there (dark), the keyboard's area filled in grey: the keyboard is
/// another window and is not drawn.
@MainActor
final class ComposerLayoutTests: StubbedAppTestCase {
    /// Neutral filler, long enough to scroll inside the box on any phone.
    static let longText = (1...24).map { "Paragraph \($0) of the filler text, long enough to wrap onto a second line." }
        .joined(separator: "\n")
    /// The thread of `node_detail.json`.
    private static let threadId = 201084

    private var window: UIWindow?

    override func setUp() async throws {
        try await super.setUp()
        var node = try XCTUnwrap(JSONSerialization.jsonObject(with: try fixture("node_detail.json")) as? [String: Any])
        node["content"] = Self.longText
        let nodeData = try JSONSerialization.data(withJSONObject: node)
        let draft = try JSONSerialization.data(withJSONObject: [
            "id": 1, "content": Self.longText, "updated_at": "2026-12-17T08:00:00Z",
        ])
        StubURLProtocol.install { request in
            let path = request.url?.path(percentEncoded: true) ?? ""
            switch (request.httpMethod ?? "", path) {
            case ("GET", "/api/drafts/"): return StubResponse(status: 200, chunks: [draft])
            case ("GET", "/api/nodes/\(Self.threadId)"): return StubResponse(status: 200, chunks: [nodeData])
            default: return .json(404, #"{"error":"not found"}"#)
            }
        }
    }

    override func tearDown() async throws {
        if let window {
            window.endEditing(true)
            window.rootViewController?.presentedViewController?.dismiss(animated: false)
            RunLoop.main.run(until: Date().addingTimeInterval(0.3))
            window.isHidden = true
        }
        window = nil
        try await super.tearDown()
    }

    /// `page`, with `sheet` presented over it as the screens present theirs.
    private struct SheetOver: View {
        let page: AnyView
        let sheet: AnyView
        @State private var shown = false

        var body: some View {
            page
                .sheet(isPresented: $shown) { sheet }
                .onAppear { shown = true }
        }
    }

    // MARK: The screens

    func testTextMode() throws {
        app.router.setPath([.textMode()], for: .reflect)
        try check("text-mode", AnyView(MainTabView()), keepsWhatIsAbove: true)
    }

    /// A thread's reply form takes the visible part and is scrolled into view
    /// (PR 899): the thread above makes room for the reply.
    func testAThreadsReplyForm() throws {
        app.router.setPath([.thread(id: Self.threadId, awaitLLM: nil)], for: .reflect)
        try check("thread-reply", AnyView(MainTabView()), keepsWhatIsAbove: false)
    }

    func testWriteNewEntry() throws {
        let page = AnyView(NavigationStack { LooreColor.bgDeep.ignoresSafeArea() })
        try check("write-new-entry", AnyView(SheetOver(page: page, sheet: AnyView(WriteNewEntrySheet(craftMode: false)))),
                  keepsWhatIsAbove: true)
    }

    func testEditText() throws {
        let config = NodeFormConfig(edit: .init(nodeId: Self.threadId, initialContent: Self.longText,
                                                initialPrivacy: .private, initialAIUsage: .chat))
        let sheet = AnyView(NodeFormSheet(title: "Edit Text", config: config, onSuccess: { _ in }, onClose: {}))
        let page = AnyView(NavigationStack { LooreColor.bgDeep.ignoresSafeArea() })
        try check("edit-text", AnyView(SheetOver(page: page, sheet: sheet)), keepsWhatIsAbove: true)
    }

    // MARK: Checking

    /// Shows `view`, focuses the form's text with the caret at the end, checks
    /// the layout, types one more line and checks it again. `keepsWhatIsAbove`:
    /// the box stays where it stood before the text had focus, so what is
    /// above it (the question, the sheet's title) stays in view.
    private func check(_ name: String, _ view: AnyView, keepsWhatIsAbove: Bool,
                       file: StaticString = #filePath, line: UInt = #line) throws {
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let window = UIWindow(windowScene: scene)
        self.window = window
        window.frame = scene.screen.bounds
        window.overrideUserInterfaceStyle = .dark
        window.rootViewController = UIHostingController(rootView: view.environment(app))
        window.makeKeyAndVisible()
        // Focused once the form is ready (an edit form shows its text before it
        // has read the entry, and takes no focus until then) and a sheet is in
        // place, as a person's tap would be.
        let text = try XCTUnwrap(wait(for: { () -> UITextView? in
            guard let text = self.editor(in: window), text.text.count > 100,
                  self.calls.contains("GET /api/drafts/"),
                  window.rootViewController?.presentedViewController?.transitionCoordinator == nil
            else { return nil }
            return text
        }), "\(name): the form's text with the draft", file: file, line: line)
        RunLoop.main.run(until: Date().addingTimeInterval(0.5))
        try draw("\(name)-before-focus", window)
        let topBefore = text.convert(text.bounds, to: window).minY
        XCTAssertTrue(text.becomeFirstResponder(), file: file, line: line)
        text.selectedRange = NSRange(location: (text.text as NSString).length, length: 0)
        settle(text, in: window)
        try verify(name, text, in: window, file: file, line: line)
        if keepsWhatIsAbove {
            XCTAssertEqual(text.convert(text.bounds, to: window).minY, topBefore, accuracy: 1,
                           "\(name): the box stays where it stood, so what is above it stays in view",
                           file: file, line: line)
        }

        text.insertText("\nOne more typed line of the filler text.")
        settle(text, in: window)
        try verify("\(name) (typed)", text, in: window, file: file, line: line)

        XCTAssertTrue(text.resignFirstResponder(), file: file, line: line)
        settle(text, in: window)
        try draw("\(name)-keyboard-closed", window)
    }

    /// What the report was about, on the measured screen:
    /// - the text is longer than its box and scrolls inside it;
    /// - the box's bottom border is drawn just under the text, its padding
    ///   apart (no empty box under a cut line), and a margin above the
    ///   pinned row (not under it);
    /// - the box's top border is in view;
    /// - the caret's line is inside the text and the visible part.
    /// The visible part is UIKit's: the scroll view's frame less its content
    /// insets (the top bar; nothing at the bottom, where the pinned row is).
    /// The border is found in the drawn screen: the first pixel of the
    /// focused border's accent colour under the text.
    private func verify(_ name: String, _ text: UITextView, in window: UIWindow,
                        file: StaticString, line: UInt) throws {
        let scroll = try XCTUnwrap(enclosingScrollView(of: text), file: file, line: line)
        let scrollFrame = scroll.convert(scroll.bounds, to: window)
        let visible = CGRect(x: scrollFrame.minX, y: scrollFrame.minY + scroll.adjustedContentInset.top,
                             width: scrollFrame.width,
                             height: scrollFrame.height - scroll.adjustedContentInset.top
                                 - scroll.adjustedContentInset.bottom)
        let frame = text.convert(text.bounds, to: window)
        let padding = NodeFormActionPlacement.editorVerticalPadding / 2
        let margin = NodeFormActionPlacement.viewportMargin
        XCTAssertTrue(text.isFirstResponder, "\(name): focused", file: file, line: line)
        XCTAssertGreaterThan(text.contentSize.height, text.bounds.height + 1,
                             "\(name): the text is longer than its box", file: file, line: line)
        let image = try draw(name, window)
        let border = firstAccentRow(in: image, x: frame.minX + 30, from: frame.maxY + 1, to: visible.maxY)
        XCTAssertNotNil(border, "\(name): the box's bottom border shows above the pinned row (visible part \(visible))",
                        file: file, line: line)
        if let border {
            XCTAssertEqual(border, frame.maxY + padding - 1, accuracy: 1.5,
                           "\(name): the box ends just under the text (text ends at \(frame.maxY))",
                           file: file, line: line)
            XCTAssertLessThanOrEqual(border + 1 + margin, visible.maxY + 1,
                                     "\(name): a margin between the box and the pinned row", file: file, line: line)
        }
        XCTAssertGreaterThanOrEqual(frame.minY - padding - margin, visible.minY - 1,
                                    "\(name): the box's top border is in view (visible part \(visible))",
                                    file: file, line: line)
        // On the text's last line the caret's rectangle reaches up to a point
        // past the end of the text's content, where the text view cannot
        // scroll (seen on an iPhone Air's 3× screen, not on a 2× one).
        let caret = text.convert(text.caretRect(for: text.endOfDocument), to: window)
        XCTAssertGreaterThanOrEqual(caret.minY, max(frame.minY, visible.minY) - 0.5,
                                    "\(name): the caret's line is in view", file: file, line: line)
        XCTAssertLessThanOrEqual(caret.maxY, min(frame.maxY, visible.maxY) + 1.5,
                                 "\(name): the caret's line is in view", file: file, line: line)
    }

    /// The first row, in points, from `from` down to `to` at `x`, whose pixel
    /// has the focused border's accent colour (warm: red well above blue),
    /// where the box's fill, the page and the sheet are neutral greys.
    private func firstAccentRow(in image: UIImage, x: CGFloat, from top: CGFloat, to bottom: CGFloat) -> CGFloat? {
        guard let cgImage = image.cgImage else { return nil }
        let width = cgImage.width, height = cgImage.height
        var pixels = [UInt8](repeating: 0, count: width * height * 4)
        let drawn = pixels.withUnsafeMutableBytes { buffer -> Bool in
            guard let context = CGContext(data: buffer.baseAddress, width: width, height: height, bitsPerComponent: 8,
                                          bytesPerRow: width * 4, space: CGColorSpaceCreateDeviceRGB(),
                                          bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return false }
            context.draw(cgImage, in: CGRect(x: 0, y: 0, width: width, height: height))
            return true
        }
        guard drawn else { return nil }
        let scale = CGFloat(width) / image.size.width
        let column = Int(x * scale)
        var row = Int(top * scale)
        while row < min(height, Int(bottom * scale)) {
            let i = (row * width + column) * 4
            let (r, g, b) = (Int(pixels[i]), Int(pixels[i + 1]), Int(pixels[i + 2]))
            if r > 90, r - b > 35, r >= g, g >= b { return CGFloat(row) / scale }
            row += 1
        }
        return nil
    }

    /// The editable text view (a thread's bubbles hold selectable ones).
    private func editor(in view: UIView) -> UITextView? {
        if let text = view as? UITextView, text.isEditable { return text }
        for sub in view.subviews {
            if let found = editor(in: sub) { return found }
        }
        return nil
    }

    private func enclosingScrollView(of view: UIView) -> UIScrollView? {
        var current = view.superview
        while let candidate = current {
            if let scroll = candidate as? UIScrollView { return scroll }
            current = candidate.superview
        }
        return nil
    }

    /// Polls `find` while the run loop runs, up to `timeout` seconds. Not
    /// `async`: while an async test spins the run loop, the views' own tasks
    /// do not run.
    private func wait<T>(for find: () -> T?, timeout: TimeInterval = 6) -> T? {
        let end = Date().addingTimeInterval(timeout)
        while Date() < end {
            if let found = find() { return found }
            RunLoop.main.run(until: Date().addingTimeInterval(0.1))
        }
        return find()
    }

    /// Runs the run loop until the keyboard, the text and the scroll have come
    /// to rest: the text's frame and offset unchanged for half a second.
    private func settle(_ text: UITextView, in window: UIWindow, timeout: TimeInterval = 6) {
        func state() -> [CGFloat] {
            let frame = text.convert(text.bounds, to: window)
            return [frame.minY, frame.height, text.contentOffset.y, text.contentSize.height]
        }
        RunLoop.main.run(until: Date().addingTimeInterval(0.5))
        var last = state()
        var still = 0
        let end = Date().addingTimeInterval(timeout)
        while still < 5, Date() < end {
            RunLoop.main.run(until: Date().addingTimeInterval(0.1))
            let now = state()
            still = now == last ? still + 1 : 0
            last = now
        }
    }

    /// The window drawn as it shows; with `TEST_RUNNER_LOORE_SNAPSHOT_DIR`
    /// set, also written there with the keyboard's area in grey.
    @discardableResult
    private func draw(_ name: String, _ window: UIWindow) throws -> UIImage {
        let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
            _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        guard let path = ProcessInfo.processInfo.environment["LOORE_SNAPSHOT_DIR"], !path.isEmpty else { return image }
        let keyboard = window.rootViewController?.view.keyboardLayoutGuide.layoutFrame ?? .zero
        let shown = UIGraphicsImageRenderer(bounds: window.bounds).image { context in
            image.draw(at: .zero)
            guard keyboard.height > 100 else { return }
            UIColor(white: 0.22, alpha: 1).setFill()
            context.fill(keyboard)
            let label = NSAttributedString(string: "keyboard", attributes: [
                .font: UIFont.systemFont(ofSize: 15), .foregroundColor: UIColor(white: 0.7, alpha: 1),
            ])
            label.draw(at: CGPoint(x: keyboard.minX + 16, y: keyboard.minY + 16))
        }
        let file = name.replacingOccurrences(of: " (typed)", with: "-typed")
        try shown.pngData()?.write(to: URL(fileURLWithPath: path).appendingPathComponent("\(file).png"))
        return image
    }
}
