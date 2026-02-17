import CoreLocation
import Foundation

class LocationDelegate: NSObject, CLLocationManagerDelegate {
    var location: CLLocation?
    var error: Error?
    var done = false
    var authorized = false

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        switch manager.authorizationStatus {
        case .authorizedAlways, .authorizedWhenInUse:
            authorized = true
            manager.startUpdatingLocation()
        case .denied, .restricted:
            error = NSError(
                domain: "LocationInserter",
                code: 1,
                userInfo: [NSLocalizedDescriptionKey:
                    "Location Services denied. Grant access in:\n" +
                    "  System Settings > Privacy & Security > Location Services"]
            )
            done = true
        case .notDetermined:
            break // Waiting for user response to prompt
        @unknown default:
            break
        }
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        if let loc = locations.first {
            location = loc
            done = true
            manager.stopUpdatingLocation()
        }
    }

    func locationManager(_: CLLocationManager, didFailWithError error: Error) {
        // Ignore errors before authorization is confirmed
        guard authorized else { return }
        self.error = error
        done = true
    }
}

let delegate = LocationDelegate()
let manager = CLLocationManager()
manager.delegate = delegate
manager.requestWhenInUseAuthorization()

let deadline = Date().addingTimeInterval(15)
while !delegate.done, Date() < deadline {
    RunLoop.current.run(until: Date().addingTimeInterval(0.1))
}

if let loc = delegate.location {
    print("\(loc.coordinate.latitude),\(loc.coordinate.longitude),\(loc.altitude)")
} else if let err = delegate.error {
    fputs("Error: \(err.localizedDescription)\n", stderr)
    exit(1)
} else {
    fputs("Error: No location fix within timeout\n", stderr)
    exit(1)
}
