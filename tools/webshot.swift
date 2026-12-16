// Renders a local HTML file in WebKit at phone size and saves a PNG: webshot in.html out.png
import AppKit
import WebKit

class Shot: NSObject, WKNavigationDelegate {
    let web = WKWebView(frame: NSRect(x: 0, y: 0, width: 390, height: 844))
    let out: String
    init(_ input: String, _ out: String) {
        self.out = out
        super.init()
        web.navigationDelegate = self
        let url = URL(fileURLWithPath: input)
        web.loadFileURL(url, allowingReadAccessTo: url.deletingLastPathComponent())
    }
    func webView(_ w: WKWebView, didFinish n: WKNavigation!) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) {
            w.evaluateJavaScript("document.documentElement.scrollHeight") { h, _ in
                w.frame.size.height = max(844, CGFloat((h as? Int) ?? 844))
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) {
                    w.takeSnapshot(with: nil) { img, _ in
                        let rep = NSBitmapImageRep(data: img!.tiffRepresentation!)!
                        try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: self.out))
                        exit(0)
                    }
                }
            }
        }
    }
}
let a = CommandLine.arguments
NSApplication.shared.setActivationPolicy(.prohibited)
let shot = Shot(a[1], a[2])
DispatchQueue.main.asyncAfter(deadline: .now() + 20) { exit(1) }
RunLoop.main.run()
