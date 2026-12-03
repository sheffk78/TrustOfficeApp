const { execSync } = require('child_process');
const fs = require('fs');
const path = require('path');

async function globalTeardown(config) {
  const mongoDbPath = path.join(__dirname, '.mongodb-data');

  try {
    const pidFile = path.join(__dirname, '.pids', 'mongod.pid');
    if (fs.existsSync(pidFile)) {
      const pid = fs.readFileSync(pidFile, 'utf8').trim();
      try {
        process.kill(Number(pid), 'SIGTERM');
      } catch (e) {
        // ignore
      }
    }
  } catch (e) {
    // best-effort
  }
}

module.exports = globalTeardown;
