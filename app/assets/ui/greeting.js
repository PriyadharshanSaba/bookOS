/* bookOS greeting module: "<season> <time of day>", e.g. "Winter afternoon".
 *
 * A separate, optional feature. The home page shows whatever
 * window.bookosGreeting(date) returns, and falls back to its own "Good ..."
 * greeting if this file isn't loaded. Pure function: no network, no location
 * lookup, no dependencies; one table lookup per clock tick.
 *
 * Seasons: India, common usage (not the IMD or six-ritu calendars).
 * To change the wording or the calendar, edit the two tables below.
 */
(() => {
  "use strict";

  // One entry per month, January first.
  const SEASONS = [
    "Winter", "Winter",                       // Jan Feb
    "Summer", "Summer", "Summer",             // Mar Apr May
    "Monsoon", "Monsoon", "Monsoon", "Monsoon", // Jun Jul Aug Sep
    "Autumn", "Autumn",                       // Oct Nov
    "Winter",                                 // Dec
  ];

  // [first hour that is no longer this part, name]
  const PARTS = [[5, "night"], [12, "morning"], [17, "afternoon"], [22, "evening"], [24, "night"]];

  window.bookosGreeting = (date) => {
    const d = date || new Date();
    const h = d.getHours();
    const part = PARTS.find(([end]) => h < end)[1];
    return SEASONS[d.getMonth()] + " " + part;
  };
})();
