/**
 * pin-clock.js — freeze the wall clock for a test suite.
 *
 * WHY THIS EXISTS (2027-01-01)
 *   AnnualMinutesPage.test.js and QuarterlyMinutesPage.test.js both seeded
 *   fixtures with `fiscal_year: 2026` / `{ year: 2026, quarter: 'Q4' }` while
 *   the pages derive the year they look for from `new Date()`. That is a test
 *   that passes until the calendar rolls over and then fails forever.
 *
 *   On 2027-01-01 the pages correctly began looking for 2027 records, the
 *   fixtures still offered 2026, the duplicate/resume banners never rendered,
 *   and four tests went red on a machine where nothing had changed. The last
 *   green frontend run was 2026-12-31T20:14Z — thirteen hours earlier.
 *
 *   The product was right and the tests were time-dependent. Pinning the clock
 *   is the fix that keeps them meaningful: with the clock fixed at a known
 *   instant, `2026` in a fixture is a real assertion about the page's
 *   year-derivation logic rather than an assumption that today is still 2026.
 *
 * A derived-year fixture (`new Date().getFullYear()`) would also stop the
 * failure, but it makes the test tautological — page and fixture would consult
 * the same clock, so an off-by-one in the page's year logic could never fail.
 *
 * USAGE
 *   const { pinClock, restoreClock } = require('../../test-utils/pin-clock');
 *   beforeEach(() => pinClock('2026-12-31T12:00:00-07:00'));
 *   afterEach(() => restoreClock());
 *
 * Only `Date` is faked. setTimeout/setInterval stay real so @testing-library's
 * `waitFor` keeps polling normally. Jest 27 has no `doNotFake`, which is why
 * this patches the Date constructor directly instead of using fake timers.
 */

let _RealDate = null;

function pinClock(iso) {
  if (_RealDate) restoreClock();
  _RealDate = global.Date;

  const RealDate = _RealDate;
  const fixed = new RealDate(iso).getTime();
  if (Number.isNaN(fixed)) {
    throw new Error(`pinClock: unparseable instant ${JSON.stringify(iso)}`);
  }

  class PinnedDate extends RealDate {
    constructor(...args) {
      if (args.length === 0) {
        super(fixed);
      } else {
        super(...args);
      }
    }

    static now() {
      return fixed;
    }
  }

  // Preserve the statics callers reach for (Date.parse / Date.UTC) and the
  // prototype identity that `instanceof Date` checks rely on.
  PinnedDate.parse = RealDate.parse;
  PinnedDate.UTC = RealDate.UTC;

  global.Date = PinnedDate;
  return fixed;
}

function restoreClock() {
  if (_RealDate) {
    global.Date = _RealDate;
    _RealDate = null;
  }
}

module.exports = { pinClock, restoreClock };
