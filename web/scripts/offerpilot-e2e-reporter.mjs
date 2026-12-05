// Deliberately omit titles, locations, steps, errors, attachments and worker I/O:
// even an unexpected Playwright exception may contain private DOM/provider data.
const statuses = new Set(['passed', 'failed', 'timedOut', 'skipped', 'interrupted']);
const safeStatus = status => statuses.has(status) ? status : 'failed';

export default class PrivateReporter {
  count = 0;
  printsToStdio() { return true; }
  onBegin() { process.stdout.write('OfferPilot verification started\n'); }
  onTestEnd(_test, result) {
    process.stdout.write(`OfferPilot check ${++this.count}: ${safeStatus(result.status)}\n`);
  }
  onError() { process.stderr.write('OfferPilot verification runner failed\n'); }
  onStdOut() {}
  onStdErr() {}
  onEnd(result) { process.stdout.write(`OfferPilot verification: ${safeStatus(result.status)}\n`); }
}
