// BUILD-TIME ONLY: render the remote page in WebKit at phone size, scroll one element into view, save a PNG.
// Usage: swift pageshot.swift URL OUT.png WIDTH HEIGHT SECONDS [CSS-SELECTOR] [CLICK-SELECTOR] [SECONDS-AFTER-CLICK]
import Cocoa
import WebKit
let a = CommandLine.arguments
let url = URL(string: a[1])!, out = a[2], w = Double(a[3])!, h = Double(a[4])!, secs = Double(a[5])!
let sel = a.count > 6 ? a[6] : ""
let click = a.count > 7 ? a[7] : ""
let settle = a.count > 8 ? Double(a[8])! : 2.5
let setup = ProcessInfo.processInfo.environment["PAGESHOT_JS"] ?? ""   // runs first (e.g. set a layout), before the click
let app = NSApplication.shared
let cfg = WKWebViewConfiguration()
let win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: w, height: h), styleMask: [.borderless], backing: .buffered, defer: false)
let web = WKWebView(frame: NSRect(x: 0, y: 0, width: w, height: h), configuration: cfg)
web.customUserAgent = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
win.contentView = web
win.orderBack(nil)
web.load(URLRequest(url: url))
DispatchQueue.main.asyncAfter(deadline: .now() + secs) {
    if !setup.isEmpty { web.evaluateJavaScript(setup) { _, e in if let e = e { print("setup error:", e) } } }
    if !click.isEmpty { web.evaluateJavaScript("document.querySelector('\(click)').click()") { _, _ in } }
    let js = sel.isEmpty ? "0" : "(function(){var e=document.querySelector('\(sel)');var p=e.previousElementSibling;(p||e).scrollIntoView({block:'start'});return 1})()"
    web.evaluateJavaScript(js) { _, _ in
        DispatchQueue.main.asyncAfter(deadline: .now() + settle) {
            web.takeSnapshot(with: nil) { img, err in
                if let img = img, let t = img.tiffRepresentation, let r = NSBitmapImageRep(data: t),
                   let p = r.representation(using: .png, properties: [:]) { try? p.write(to: URL(fileURLWithPath: out)) }
                else { print("snapshot failed", err as Any) }
                exit(0)
            }
        }
    }
}
app.run()
