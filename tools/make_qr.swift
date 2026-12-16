// BUILD-TIME ONLY: print the QR code for a URL as an SVG path, to paste into server.py.
// Usage: swift tools/make_qr.swift URL
import CoreImage
import Foundation

let f = CIFilter(name: "CIQRCodeGenerator")!
f.setValue(CommandLine.arguments[1].data(using: .utf8), forKey: "inputMessage")
f.setValue("M", forKey: "inputCorrectionLevel")
let image = f.outputImage!
let w = Int(image.extent.width)
var px = [UInt8](repeating: 0, count: w * w * 4)
CIContext().render(image, toBitmap: &px, rowBytes: w * 4, bounds: image.extent, format: .RGBA8, colorSpace: CGColorSpaceCreateDeviceRGB())
var path = ""
for y in 0..<w { for x in 0..<w where px[(y * w + x) * 4] < 128 { path += "M\(x) \(y)h1v1h-1z" } }
print("\(w) \(path)")
