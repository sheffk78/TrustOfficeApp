const fs = require('fs');
const path = require('path');

class SummaryReporter {
  constructor(options = {}) {
    this.outputFile = options.outputFile || path.join(__dirname, 'results', 'e2e-summary.json');
    this.failures = [];
    this.stats = { passed: 0, failed: 0, flaky: 0, skipped: 0, total: 0 };
  }

  onBegin(config, suite) {
    this.start = Date.now();
  }

  onTestEnd(test, result) {
    this.stats.total += 1;
    if (result.status === 'passed') this.stats.passed += 1;
    else if (result.status === 'failed') this.stats.failed += 1;
    else if (result.status === 'timedOut') this.stats.failed += 1;
    else if (result.status === 'skipped') this.stats.skipped += 1;

    if (result.retry && result.retry > 0) {
      // Mark as flaky if it passed on a retry
      if (result.status === 'passed') {
        this.stats.flaky += 1;
      }
    }

    if (result.status === 'failed' || result.status === 'timedOut') {
      const message = (result.error?.message || result.error?.stack || 'Unknown error')
        .toString()
        .slice(0, 500);
      this.failures.push({
        title: test.titlePath().join(' > '),
        message,
      });
    }
  }

  onEnd(result) {
    fs.mkdirSync(path.dirname(this.outputFile), { recursive: true });
    const summary = {
      ...this.stats,
      failures: this.failures,
      status: result.status,
      durationMs: Date.now() - this.start,
    };
    fs.writeFileSync(this.outputFile, JSON.stringify(summary, null, 2));
  }
}

module.exports = SummaryReporter;
