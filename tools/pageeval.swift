// BUILD-TIME ONLY: load the remote page in WebKit at a given size, run a script, print what it returns (as JSON).
// Usage: swift pageeval.swift URL WIDTH HEIGHT SECONDS 'JS expression returning a value'
// The expression runs after SECONDS; a Promise is awaited (callAsyncJavaScript).
import Cocoa
import WebKit
let a = CommandLine.arguments
let url = URL(string: a[1])!, w = Double(a[2])!, h = Double(a[3])!, secs = Double(a[4])!, js = a[5]
let app = NSApplication.shared
let win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: w, height: h), styleMask: [.borderless], backing: .buffered, defer: false)
let web = WKWebView(frame: NSRect(x: 0, y: 0, width: w, height: h), configuration: WKWebViewConfiguration())
web.customUserAgent = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
win.contentView = web
win.orderBack(nil)
web.load(URLRequest(url: url))
DispatchQueue.main.asyncAfter(deadline: .now() + secs) {
    web.callAsyncJavaScript("return JSON.stringify(await (async()=>{" + js + "})())", arguments: [:], in: nil, in: .page) { r in
        switch r {
        case .success(let v): print(v as? String ?? "\(v)")
        case .failure(let e): print("error:", e)
        }
        exit(0)
    }
}
app.run()
