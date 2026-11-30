/**
 * bookOS: Google Calendar -> JSON for the "commitment" tile on the phone.
 *
 * Deploy once (script.google.com -> New project -> paste this file):
 *   1. Use YOUR copy: userdata/google-calendar.gs (make calendar-setup writes
 *      it with a random KEY). This template only has a placeholder.
 *   2. Deploy -> New deployment -> type "Web app":
 *        Execute as: Me      Who has access: Anyone
 *      Authorize (it reads your calendar), copy the Web app URL (ends in /exec)
 *      into userdata/calendar.env as CALENDAR_URL=..., then: make phone-sync
 * The URL alone returns nothing: every request must carry ?key=KEY.
 * Google expands repeating events here, so the phone gets plain start/end times.
 */
const KEY = 'REPLACE-WITH-YOUR-KEY';
const CALENDARS = ['primary'];          // or calendar IDs, e.g. 'family@group.calendar.google.com'
const PAST_HOURS = 12, AHEAD_HOURS = 96;   // the phone's agenda shows today + the next 3 days

function doGet(e) {
  if (!e || !e.parameter || e.parameter.key !== KEY) return json({ error: 'forbidden' });
  const now = new Date();
  const from = new Date(now.getTime() - PAST_HOURS * 3600e3);
  const to = new Date(now.getTime() + AHEAD_HOURS * 3600e3);
  const events = [];
  for (const id of CALENDARS) {
    const cal = id === 'primary' ? CalendarApp.getDefaultCalendar() : CalendarApp.getCalendarById(id);
    if (!cal) continue;
    for (const ev of cal.getEvents(from, to)) {
      if (ev.isAllDayEvent()) continue;                          // holidays, birthdays: not commitments
      if (ev.getMyStatus() === CalendarApp.GuestStatus.NO) continue;   // declined
      events.push({ title: ev.getTitle(), start: ev.getStartTime().toISOString(), end: ev.getEndTime().toISOString() });
    }
  }
  events.sort((a, b) => (a.start < b.start ? -1 : 1));
  return json({ generated: now.toISOString(), events });
}

function json(o) {
  return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON);
}
