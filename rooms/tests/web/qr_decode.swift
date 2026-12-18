// Decodes QR codes in BMP files with Apple's Vision framework (an independent decoder).
// Usage: swift qr_decode.swift <file.bmp>...   prints one line per file: <file>\t<payload or ERROR>
import Foundation
import CoreImage
import Vision

for path in CommandLine.arguments.dropFirst() {
  guard let image = CIImage(contentsOf: URL(fileURLWithPath: path)) else {
    print("\(path)\tERROR cannot read")
    continue
  }
  let request = VNDetectBarcodesRequest()
  request.symbologies = [.qr]
  let handler = VNImageRequestHandler(ciImage: image, options: [:])
  do {
    try handler.perform([request])
    let payloads = (request.results ?? []).compactMap { $0.payloadStringValue }
    if let first = payloads.first {
      // escape newlines and tabs so one result stays on one line
      let safe = first.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\n", with: "\\n").replacingOccurrences(of: "\t", with: "\\t")
      print("\(path)\t\(safe)")
    } else {
      print("\(path)\tERROR no code found")
    }
  } catch {
    print("\(path)\tERROR \(error)")
  }
}
