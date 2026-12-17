// BUILD-TIME ONLY: load a TV scene page in WebKit at 1920x1080, wait, print what the scene reported (stats and
// errors via postMessage) and save a screenshot. Usage: swift sceneshot.swift URL OUT.png SECONDS
import Cocoa
import WebKit
let a = CommandLine.arguments
let url = URL(string: a[1])!, out = a[2], secs = Double(a.count > 3 ? a[3] : "8")!
class D: NSObject, WKScriptMessageHandler {
    func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) { print("msg:", m.body) }
}
let app = NSApplication.shared
let cfg = WKWebViewConfiguration()
let d = D()
cfg.userContentController.add(d, name: "log")
let hook = "window.addEventListener('message',e=>{try{window.webkit.messageHandlers.log.postMessage(JSON.stringify(e.data))}catch(x){}});"
cfg.userContentController.addUserScript(WKUserScript(source: hook, injectionTime: .atDocumentStart, forMainFrameOnly: false))
let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1920, height: 1080), styleMask: [.borderless], backing: .buffered, defer: false)
let web = WKWebView(frame: NSRect(x: 0, y: 0, width: 1920, height: 1080), configuration: cfg)
w.contentView = web
w.orderBack(nil)
web.load(URLRequest(url: url))
DispatchQueue.main.asyncAfter(deadline: .now() + secs) {
    web.takeSnapshot(with: nil) { img, err in
        if let img = img, let t = img.tiffRepresentation, let r = NSBitmapImageRep(data: t),
           let p = r.representation(using: .png, properties: [:]) { try? p.write(to: URL(fileURLWithPath: out)) }
        else { print("snapshot failed", err as Any) }
        exit(0)
    }
}
app.run()
