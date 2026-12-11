import CoreLocation
import Foundation

class LocationDelegate: NSObject, CLLocationManagerDelegate {
    var location: CLLocation?
    var error: Error?
    var done = false
    var authorized = false

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        fputs("status: authorization=\(manager.authorizationStatus.rawValue)\n", stderr)
        switch manager.authorizationStatus {
        case .authorizedAlways, .authorizedWhenInUse:
            authorized = true
            manager.startUpdatingLocation()
        case .denied, .restricted:
            error = NSError(
                domain: "LocationInserter",
                code: 1,
                userInfo: [
                    NSLocalizedDescriptionKey:
                        "Location Services denied. Grant access in:\n" +
                        "  System Settings > Privacy & Security > Location Services",
                ]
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
        // kCLErrorLocationUnknown is transient: CoreLocation continues to try,
        // and a fix or a different error follows. Wait for the deadline instead.
        if let clError = error as? CLError, clError.code == .locationUnknown {
            fputs("status: transient locationUnknown, waiting\n", stderr)
            return
        }
        self.error = error
        done = true
    }
}

let delegate = LocationDelegate()
let manager = CLLocationManager()
manager.delegate = delegate
manager.requestWhenInUseAuthorization()

let deadline = Date().addingTimeInterval(25)
while !delegate.done, Date() < deadline {
    RunLoop.current.run(until: Date().addingTimeInterval(0.1))
}

if let loc = delegate.location {
    print("\(loc.coordinate.latitude),\(loc.coordinate.longitude),\(loc.altitude)")
} else if let cached = manager.location {
    // No fresh fix before the deadline. Use the last fix that macOS holds.
    let age = Int(-cached.timestamp.timeIntervalSinceNow)
    fputs("status: no fresh fix, using cached location (\(age)s old)\n", stderr)
    print("\(cached.coordinate.latitude),\(cached.coordinate.longitude),\(cached.altitude)")
} else if let err = delegate.error {
    fputs("Error: \(err.localizedDescription)\n", stderr)
    exit(1)
} else {
    fputs("Error: No location fix within timeout\n", stderr)
    exit(1)
}
