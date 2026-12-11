// Agents Workbench image helper.
// Opens Apple's Image Playground with a description already filled in; the image the user picks is
// saved as PNG. Usage: ImageHelper "<description>" <output.png>
// The result goes to "<output.png>.status" ("ok", "cancelled" or "error: …"), because `open -W`
// does not pass the exit code back.
import AppKit
import ImageIO
import ImagePlayground
import UniformTypeIdentifiers

let args = CommandLine.arguments
guard args.count >= 3 else {
    FileHandle.standardError.write("usage: ImageHelper <description> <output.png>\n".data(using: .utf8)!)
    exit(1)
}
let prompt = args[1]
let output = URL(fileURLWithPath: args[2])
let status = URL(fileURLWithPath: args[2] + ".status")

func finish(_ text: String, _ code: Int32) -> Never {
    try? text.write(to: status, atomically: true, encoding: .utf8)
    exit(code)
}

/// Image Playground hands back a HEIC file; models and browsers want PNG.
func savePNG(from url: URL, to out: URL) throws {
    guard let src = CGImageSourceCreateWithURL(url as CFURL, nil),
          let image = CGImageSourceCreateImageAtIndex(src, 0, nil),
          let dest = CGImageDestinationCreateWithURL(out as CFURL, UTType.png.identifier as CFString, 1, nil)
    else { throw CocoaError(.fileReadCorruptFile) }
    CGImageDestinationAddImage(dest, image, nil)
    guard CGImageDestinationFinalize(dest) else { throw CocoaError(.fileWriteUnknown) }
}

final class Delegate: NSObject, NSApplicationDelegate, ImagePlaygroundViewController.Delegate {
    var window: NSWindow!

    func applicationDidFinishLaunching(_ n: Notification) {
        guard ImagePlaygroundViewController.isAvailable else {
            finish("error: Image Playground is not available on this Mac (it needs Apple Intelligence)", 1)
        }
        let vc = ImagePlaygroundViewController()
        vc.concepts = [.text(prompt)]
        vc.delegate = self
        window = NSWindow(contentViewController: vc)
        window.title = "Agents Workbench · Image Playground"
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func imagePlaygroundViewController(_ c: ImagePlaygroundViewController, didCreateImageAt url: URL) {
        do {
            try FileManager.default.createDirectory(at: output.deletingLastPathComponent(), withIntermediateDirectories: true)
            try? FileManager.default.removeItem(at: output)
            try savePNG(from: url, to: output)
            finish("ok", 0)
        } catch {
            finish("error: \(error.localizedDescription)", 1)
        }
    }

    func imagePlaygroundViewControllerDidCancel(_ c: ImagePlaygroundViewController) { finish("cancelled", 2) }

    func applicationShouldTerminateAfterLastWindowClosed(_ s: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ n: Notification) {
        if !FileManager.default.fileExists(atPath: status.path) { try? "cancelled".write(to: status, atomically: true, encoding: .utf8) }
    }
}

let app = NSApplication.shared
let delegate = Delegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
