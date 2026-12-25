// The pages of prove.js in WebKit, the engine of Safari and of every browser on an iPhone (macOS only):
//     swiftc -o /tmp/own-home-webkit webkit.swift
//     node prove.js serve
//     /tmp/own-home-webkit http://127.0.0.1:5053/as-built 16 'JSON.stringify(window.SAID)'
// What arrives is printed by prove.js. Names that are looked up can't be seen here.
import WebKit
import AppKit
let args = CommandLine.arguments
let url = URL(string: args[1])!, wait = Double(args[2])!, expr = args[3]
let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let cfg = WKWebViewConfiguration(); cfg.websiteDataStore = .nonPersistent()
let v = WKWebView(frame: NSRect(x:0,y:0,width:1100,height:800), configuration: cfg)
// In a window far outside the screen: a view without one is "hidden", and WebKit lets hidden pages stand still.
let w = NSWindow(contentRect: NSRect(x: -9000, y: -9000, width: 1100, height: 800), styleMask: [.borderless], backing: .buffered, defer: false)
w.contentView = v
let off = NSSelectorFromString("_setWindowOcclusionDetectionEnabled:")
if v.responds(to: off) { typealias F = @convention(c) (AnyObject, Selector, Bool) -> Void; unsafeBitCast(v.method(for: off), to: F.self)(v, off, false) }
w.orderFrontRegardless()
v.load(URLRequest(url: url))
DispatchQueue.main.asyncAfter(deadline: .now()+wait) {
  v.evaluateJavaScript(expr) { r, e in print(r ?? "nil", e.map{String(describing:$0)} ?? ""); exit(0) }
}
app.run()
