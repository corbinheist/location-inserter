import CoreLocation
import Foundation

/// Print one position as `lat,lon,alt,fix_epoch,h_accuracy`.
/// The altitude field is empty when CoreLocation reports no valid altitude
/// (verticalAccuracy <= 0). fix_epoch is the fix time in seconds since 1970.
func emit(_ loc: CLLocation) {
    let alt = loc.verticalAccuracy > 0 ? String(loc.altitude) : ""
    let fields = [
        String(loc.coordinate.latitude),
        String(loc.coordinate.longitude),
        alt,
        String(loc.timestamp.timeIntervalSince1970),
        String(loc.horizontalAccuracy),
    ]
    print(fields.joined(separator: ","))
}

/// A fix with a negative horizontal accuracy has no valid coordinates.
func isValid(_ loc: CLLocation) -> Bool {
    loc.horizontalAccuracy >= 0
}

/// A fix younger than this ends the wait. CoreLocation often delivers its cached
/// fix first, so an older fix is kept, and the helper waits for a fresh one.
let freshAge: TimeInterval = 60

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
        // CoreLocation orders the fixes from oldest to newest. Keep the newest valid
        // fix, and stop only when it is fresh.
        guard let loc = locations.last(where: isValid) else { return }
        if location.map({ loc.timestamp > $0.timestamp }) ?? true {
            location = loc
        }
        let age = -loc.timestamp.timeIntervalSinceNow
        if age <= freshAge {
            done = true
            manager.stopUpdatingLocation()
        } else {
            fputs("status: fix is \(Int(age))s old, waiting for a fresh fix\n", stderr)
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

let start = Date()
let deadline = start.addingTimeInterval(25)
/// With an old fix in hand, wait at most this long for a fresh one.
let staleWait: TimeInterval = 10
while !delegate.done, Date() < deadline {
    if delegate.location != nil, Date().timeIntervalSince(start) > staleWait {
        break
    }
    RunLoop.current.run(until: Date().addingTimeInterval(0.1))
}

if let loc = delegate.location {
    emit(loc)
} else if let cached = manager.location, isValid(cached) {
    // No fresh fix before the deadline. Use the last fix that macOS holds.
    let age = Int(-cached.timestamp.timeIntervalSinceNow)
    fputs("status: no fresh fix, using cached location (\(age)s old)\n", stderr)
    emit(cached)
} else if let err = delegate.error {
    fputs("Error: \(err.localizedDescription)\n", stderr)
    exit(1)
} else {
    fputs("Error: No location fix within timeout\n", stderr)
    exit(1)
}
