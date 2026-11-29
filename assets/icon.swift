import AppKit
let S: CGFloat = 1024
let img = NSImage(size: NSSize(width: S, height: S))
img.lockFocus()
let r = NSRect(x: 80, y: 80, width: S - 160, height: S - 160)
let path = NSBezierPath(roundedRect: r, xRadius: 190, yRadius: 190)
NSGradient(colors: [NSColor(red: 1, green: 0.35, blue: 0.21, alpha: 1), NSColor(red: 1, green: 0.69, blue: 0.13, alpha: 1)])!.draw(in: path, angle: -45)
// film frames grid
NSColor(white: 1, alpha: 0.22).setFill()
for i in 0..<3 { for j in 0..<3 { NSBezierPath(roundedRect: NSRect(x: 200 + CGFloat(i) * 215, y: 200 + CGFloat(j) * 215, width: 180, height: 180), xRadius: 34, yRadius: 34).fill() } }
// magnifier
let cfg = NSImage.SymbolConfiguration(pointSize: 470, weight: .bold)
if let sym = NSImage(systemSymbolName: "magnifyingglass", accessibilityDescription: nil)?.withSymbolConfiguration(cfg) {
    let t = NSImage(size: sym.size); t.lockFocus(); NSColor.white.set(); NSRect(origin: .zero, size: sym.size).fill(); sym.draw(at: .zero, from: .zero, operation: .destinationIn, fraction: 1); t.unlockFocus()
    t.draw(in: NSRect(x: (S - sym.size.width) / 2, y: (S - sym.size.height) / 2, width: sym.size.width, height: sym.size.height))
}
img.unlockFocus()
let rep = NSBitmapImageRep(data: img.tiffRepresentation!)!
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: "icon_1024.png"))
