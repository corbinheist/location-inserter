import EventKit
import Foundation

struct EventRecord: Encodable {
    let title: String
    let calendar: String
    let start: Double
    let end: Double
}

func parseArgs() -> (bufferMinutes: Int, calendars: Set<String>) {
    var bufferMinutes = 45
    var calendars = Set<String>()
    var i = 1
    let args = CommandLine.arguments
    while i < args.count {
        switch args[i] {
        case "--buffer-minutes":
            if i + 1 < args.count, let value = Int(args[i + 1]), value >= 0 {
                bufferMinutes = value
                i += 1
            }
        case "--calendar":
            if i + 1 < args.count {
                calendars.insert(args[i + 1])
                i += 1
            }
        default:
            break
        }
        i += 1
    }
    return (bufferMinutes, calendars)
}

func requestAccessIfNeeded(_ store: EKEventStore) -> Bool {
    let status = EKEventStore.authorizationStatus(for: .event)
    if status == .fullAccess {
        return true
    }
    if status != .notDetermined {
        return false
    }
    let semaphore = DispatchSemaphore(value: 0)
    var granted = false
    store.requestFullAccessToEvents { ok, _ in
        granted = ok
        semaphore.signal()
    }
    _ = semaphore.wait(timeout: .now() + 5)
    return granted
}

let (bufferMinutes, calendarFilter) = parseArgs()
let store = EKEventStore()
guard requestAccessIfNeeded(store) else {
    print("[]")
    exit(0)
}

let now = Date()
let bufferSeconds = TimeInterval(bufferMinutes * 60)
let startDate = now.addingTimeInterval(-bufferSeconds)
let endDate = now.addingTimeInterval(bufferSeconds)

let matchedCalendars: [EKCalendar]?
if calendarFilter.isEmpty {
    matchedCalendars = nil
} else {
    let filtered = store.calendars(for: .event).filter { calendarFilter.contains($0.title) }
    if filtered.isEmpty {
        print("[]")
        exit(0)
    }
    matchedCalendars = filtered
}

let predicate = store.predicateForEvents(
    withStart: startDate,
    end: endDate,
    calendars: matchedCalendars
)
let events = store.events(matching: predicate)
    .filter { !$0.isAllDay }
    .map { ev in
        EventRecord(
            title: ev.title ?? "",
            calendar: ev.calendar.title,
            start: ev.startDate.timeIntervalSince1970,
            end: ev.endDate.timeIntervalSince1970
        )
    }

let encoder = JSONEncoder()
if let data = try? encoder.encode(events), let text = String(data: data, encoding: .utf8) {
    print(text)
} else {
    print("[]")
}
