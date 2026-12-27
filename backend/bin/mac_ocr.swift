import Foundation
import Vision
import AppKit

guard CommandLine.arguments.count > 1 else { exit(1) }
func recognize(_ path: String) throws -> [VNRecognizedTextObservation] {
    let url = URL(fileURLWithPath: path)
    guard let img = NSImage(contentsOf: url),
          let cgImg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else { exit(2) }
    let req = VNRecognizeTextRequest()
    req.recognitionLevel = .accurate
    req.recognitionLanguages = ["zh-Hans", "zh-Hant", "en-US"]
    req.usesLanguageCorrection = true
    try VNImageRequestHandler(cgImage: cgImg, options: [:]).perform([req])
    return req.results ?? []
}

// One JSON line per tile. Keep the original text CLI unchanged for existing callers.
if CommandLine.arguments[1] == "--boxes" {
    for path in CommandLine.arguments.dropFirst(2) {
        autoreleasepool {
            do {
                let rows = try recognize(path).prefix(1000).compactMap { obs -> [String: Any]? in
                    guard let top = obs.topCandidates(1).first else { return nil }
                    let b = obs.boundingBox
                    return ["text": String(top.string.prefix(500)), "confidence": top.confidence,
                            "box": [b.minX, 1.0 - b.maxY, b.width, b.height]]
                }
                print(String(decoding: try JSONSerialization.data(withJSONObject: rows), as: UTF8.self))
            } catch {
                print("null")
            }
        }
    }
    exit(0)
}

let items = try recognize(CommandLine.arguments[1]).compactMap { obs -> (CGFloat, CGFloat, String)? in
    guard let top = obs.topCandidates(1).first else { return nil }
    return (1.0 - obs.boundingBox.midY, obs.boundingBox.minX, top.string)
}
let sorted = items.sorted { abs($0.0 - $1.0) < 0.018 ? $0.1 < $1.1 : $0.0 < $1.0 }
var lines: [String] = []
var curY: CGFloat = -1
var curLine: [String] = []
for it in sorted {
    if curY < 0 || abs(it.0 - curY) < 0.018 {
        curLine.append(it.2)
        if curY < 0 { curY = it.0 }
    } else {
        lines.append(curLine.joined(separator: "  "))
        curLine = [it.2]
        curY = it.0
    }
}
if !curLine.isEmpty { lines.append(curLine.joined(separator: "  ")) }
print(lines.joined(separator: "\n"))
