// oMLX Remote Chat photos helper: reads the Photos library (with the user's permission) for the decide tool.
// It is an app bundle because macOS asks for Photos access on behalf of an app with a usage description.
// Usage (results as JSON in <out>, since `open -W` does not pass stdout or the exit code back):
//   PhotosHelper list <request.json> <out.json>    request: {album?, since?, until?, media?: "image"|"video"|"all"}
//                                                  out: {ok, assets: [{id, file, date, media, favorite}]} or {ok:false, error}
//   PhotosHelper albums <out.json>                 out: {ok, albums: [{title, count}]}
//   PhotosHelper export <request.json> <out.json>  request: {ids, side, dir}: one JPEG per photo, named by its index
//   PhotosHelper album <request.json> <out.json>   request: {title, ids}: adds the photos to an album (created if new)
import Foundation
import ImageIO
import Photos
import UniformTypeIdentifiers

let args = CommandLine.arguments
guard args.count >= 3 else {
    FileHandle.standardError.write("usage: PhotosHelper list|albums|export|album …\n".data(using: .utf8)!)
    exit(1)
}
let outURL = URL(fileURLWithPath: args.last!)

func finish(_ value: [String: Any]) -> Never {
    if let data = try? JSONSerialization.data(withJSONObject: value, options: []) { try? data.write(to: outURL) }
    exit(0)
}
func fail(_ message: String) -> Never { finish(["ok": false, "error": message]) }

func request() -> [String: Any] {
    guard args.count >= 4, let data = try? Data(contentsOf: URL(fileURLWithPath: args[2])),
          let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { fail("bad request") }
    return obj
}

// Permission: read and write (albums). The first time macOS asks the user.
let sem = DispatchSemaphore(value: 0)
var status = PHPhotoLibrary.authorizationStatus(for: .readWrite)
if status == .notDetermined {
    PHPhotoLibrary.requestAuthorization(for: .readWrite) { s in status = s; sem.signal() }
    while sem.wait(timeout: .now() + 0.05) == .timedOut { RunLoop.main.run(until: Date().addingTimeInterval(0.05)) }
}
guard status == .authorized || status == .limited else {
    fail("no access to Photos: allow it in System Settings › Privacy & Security › Photos (oMLX Remote Chat Photos)")
}

let iso = ISO8601DateFormatter()
iso.formatOptions = [.withFullDate]

func album(named title: String) -> PHAssetCollection? {
    for type in [PHAssetCollectionType.album, .smartAlbum] {
        let found = PHAssetCollection.fetchAssetCollections(with: type, subtype: .any, options: nil)
        var match: PHAssetCollection?
        found.enumerateObjects { c, _, stop in
            if c.localizedTitle?.compare(title, options: [.caseInsensitive, .diacriticInsensitive]) == .orderedSame {
                match = c; stop.pointee = true
            }
        }
        if let match { return match }
    }
    return nil
}

func assets(withIds ids: [String]) -> [String: PHAsset] {
    var out = [String: PHAsset]()
    PHAsset.fetchAssets(withLocalIdentifiers: ids, options: nil).enumerateObjects { a, _, _ in out[a.localIdentifier] = a }
    return out
}

switch args[1] {
case "albums":
    var list = [[String: Any]]()
    for type in [PHAssetCollectionType.album, .smartAlbum] {
        PHAssetCollection.fetchAssetCollections(with: type, subtype: .any, options: nil).enumerateObjects { c, _, _ in
            let n = PHAsset.fetchAssets(in: c, options: nil).count
            if n > 0 { list.append(["title": c.localizedTitle ?? "", "count": n, "smart": type == .smartAlbum]) }
        }
    }
    finish(["ok": true, "albums": list])

case "list":
    let req = request()
    let opts = PHFetchOptions()
    opts.sortDescriptors = [NSSortDescriptor(key: "creationDate", ascending: true)]
    var preds = [NSPredicate]()
    switch req["media"] as? String ?? "image" {
    case "video": preds.append(NSPredicate(format: "mediaType == %d", PHAssetMediaType.video.rawValue))
    case "all": break
    default: preds.append(NSPredicate(format: "mediaType == %d", PHAssetMediaType.image.rawValue))
    }
    if let s = req["since"] as? String, let d = iso.date(from: s) { preds.append(NSPredicate(format: "creationDate >= %@", d as NSDate)) }
    if let s = req["until"] as? String, let d = iso.date(from: s) {
        preds.append(NSPredicate(format: "creationDate < %@", d.addingTimeInterval(86400) as NSDate))
    }
    opts.predicate = NSCompoundPredicate(andPredicateWithSubpredicates: preds)
    let result: PHFetchResult<PHAsset>
    if let title = req["album"] as? String, !title.isEmpty {
        guard let c = album(named: title) else { fail("there is no album called \(title)") }
        result = PHAsset.fetchAssets(in: c, options: opts)
    } else {
        result = PHAsset.fetchAssets(with: opts)
    }
    var list = [[String: Any]]()
    result.enumerateObjects { a, _, _ in
        let name = PHAssetResource.assetResources(for: a).first?.originalFilename ?? a.localIdentifier
        list.append(["id": a.localIdentifier, "file": name, "date": a.creationDate.map { iso.string(from: $0) } ?? "",
                     "media": a.mediaType == .video ? "video" : "image", "favorite": a.isFavorite])
    }
    finish(["ok": true, "assets": list])

case "export":
    let req = request()
    guard let ids = req["ids"] as? [String], let dir = req["dir"] as? String else { fail("bad request") }
    let side = CGFloat(req["side"] as? Int ?? 768)
    let found = assets(withIds: ids)
    let opts = PHImageRequestOptions()
    opts.isSynchronous = true
    opts.isNetworkAccessAllowed = true          // photos kept only in iCloud are downloaded
    opts.deliveryMode = .highQualityFormat
    opts.version = .current                     // with the user's edits
    var written = [String]()
    var problems = [String]()
    for (i, id) in ids.enumerated() {
        guard let a = found[id] else { problems.append("\(id): not found"); continue }
        // The original bytes (JPEG, HEIC, PNG…), reduced here with ImageIO: requestImage gives nil in a helper app.
        PHImageManager.default().requestImageDataAndOrientation(for: a, options: opts) { data, _, _, info in
            guard let data, let src = CGImageSourceCreateWithData(data as CFData, nil),
                  let cg = CGImageSourceCreateThumbnailAtIndex(src, 0, [
                      kCGImageSourceCreateThumbnailFromImageAlways: true,
                      kCGImageSourceCreateThumbnailWithTransform: true,
                      kCGImageSourceThumbnailMaxPixelSize: side] as CFDictionary) else {
                problems.append("\(id): \((info?[PHImageErrorKey] as? Error)?.localizedDescription ?? "no data")")
                return
            }
            let url = URL(fileURLWithPath: dir).appendingPathComponent("\(i).jpg")
            guard let dest = CGImageDestinationCreateWithURL(url as CFURL, UTType.jpeg.identifier as CFString, 1, nil)
            else { return }
            CGImageDestinationAddImage(dest, cg, [kCGImageDestinationLossyCompressionQuality: 0.8] as CFDictionary)
            if CGImageDestinationFinalize(dest) { written.append(id) }
        }
    }
    finish(["ok": true, "written": written.count, "problems": Array(problems.prefix(3))])

case "album":
    let req = request()
    guard let title = req["title"] as? String, !title.isEmpty, let ids = req["ids"] as? [String] else { fail("bad request") }
    let list = Array(assets(withIds: ids).values)
    var err: Error?
    let existing = album(named: title)
    do {
        try PHPhotoLibrary.shared().performChangesAndWait {
            let change = existing.flatMap { PHAssetCollectionChangeRequest(for: $0) }
                ?? PHAssetCollectionChangeRequest.creationRequestForAssetCollection(withTitle: title)
            change.addAssets(list as NSArray)
        }
    } catch { err = error }
    if let err { fail(err.localizedDescription) }
    finish(["ok": true, "added": list.count, "created": existing == nil])

default:
    fail("unknown command \(args[1])")
}
