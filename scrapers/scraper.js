#!/usr/bin/env node
/**
 * Israeli bank scraper with stdin/stdout IPC.
 * Reads one JSON config line from stdin, scrapes, handles OTP via stdin/stdout.
 *
 * Protocol:
 *   stdin  <- {"provider":"isracard","credentials":{"id":"..."},"startDate":"2025-09-01"}
 *   stdout -> {"type":"NEED_OTP","provider":"isracard"}
 *   stdin  <- 123456
 *   stdout -> {"type":"SUCCESS","accounts":[...]}
 *   stdout -> {"type":"ERROR","error":"..."}
 */

const readline = require('readline');

// Bank providers show a real browser for the user to interact with.
// They don't need the stealth plugin (which can interfere with OTP/SMS).
const BANK_PROVIDERS = ['hapoalim'];

async function main() {
  const rl = readline.createInterface({
    input: process.stdin,
    terminal: false
  });

  const pendingLines = [];
  let waitingForLine = null;

  rl.on('line', (line) => {
    const trimmed = line.trim();
    if (!trimmed) return;
    if (waitingForLine) {
      const resolve = waitingForLine;
      waitingForLine = null;
      resolve(trimmed);
    } else {
      pendingLines.push(trimmed);
    }
  });

  function readLine() {
    return new Promise((resolve) => {
      if (pendingLines.length > 0) {
        resolve(pendingLines.shift());
      } else {
        waitingForLine = resolve;
      }
    });
  }

  // Read config from first stdin line
  const configLine = await readLine();
  let config;
  try {
    config = JSON.parse(configLine);
  } catch (e) {
    process.stdout.write(JSON.stringify({ type: 'ERROR', error: 'Invalid config JSON: ' + e.message }) + '\n');
    process.exit(1);
  }

  const isBankProvider = BANK_PROVIDERS.includes(config.provider);

  // Only inject puppeteer-extra + stealth for credit card providers.
  // Bank providers (e.g. Hapoalim) open a visible browser for user interaction —
  // the stealth plugin can interfere with the bank's OTP/SMS mechanism.
  if (!isBankProvider) {
    const puppeteerExtra = require('puppeteer-extra');
    const StealthPlugin = require('puppeteer-extra-plugin-stealth');
    puppeteerExtra.use(StealthPlugin());
    require.cache[require.resolve('puppeteer')] = {
      id: require.resolve('puppeteer'),
      filename: require.resolve('puppeteer'),
      loaded: true,
      exports: puppeteerExtra,
    };
  }

  const { createScraper, CompanyTypes } = require('israeli-bank-scrapers');

  // Patch the navigation helper so waitForRedirect uses a longer timeout (120s).
  // Hapoalim's login flow waits for a redirect after OTP, and the default 20s
  // is too short — the user needs time to receive and type the SMS code.
  const navigation = require('israeli-bank-scrapers/lib/helpers/navigation');
  const _origWaitForRedirect = navigation.waitForRedirect;
  navigation.waitForRedirect = function(pageOrFrame, timeout = 120000, clientSide, ignoreList) {
    return _origWaitForRedirect(pageOrFrame, timeout, clientSide, ignoreList);
  };

  const providerMap = {
    'isracard': CompanyTypes.isracard,
    'cal': CompanyTypes.visaCal,
    'max': CompanyTypes.max,
    'hapoalim': CompanyTypes.hapoalim,
  };

  const companyId = providerMap[config.provider];
  if (!companyId) {
    process.stdout.write(JSON.stringify({ type: 'ERROR', error: `Unknown provider: ${config.provider}` }) + '\n');
    process.exit(1);
  }

  try {
    // Parse startDate as LOCAL midnight, not UTC midnight.
    // new Date('YYYY-MM-DD') treats the string as UTC, but transaction dates
    // are parsed from local date strings (e.g. Isracard's DD/MM/YYYY) without
    // a timezone, so they're also local midnight. Passing UTC midnight as the
    // cutoff would filter out any local-midnight transaction from the start day.
    const [sy, sm, sd] = config.startDate.split('-').map(Number);
    const startDate = new Date(sy, sm - 1, sd);   // local midnight

    const scraper = createScraper({
      companyId,
      showBrowser: isBankProvider,
      startDate,
      args: [
        '--no-sandbox',
        '--disable-setuid-sandbox',
      ],
      otpCodeRetriever: async () => {
        process.stdout.write(JSON.stringify({ type: 'NEED_OTP', provider: config.provider }) + '\n');
        const otp = await readLine();
        return otp;
      }
    });

    const result = await scraper.scrape(config.credentials);

    if (result.success) {
      process.stdout.write(JSON.stringify({ type: 'SUCCESS', accounts: result.accounts }) + '\n');
    } else {
      const errMsg = [result.errorType, result.errorMessage].filter(Boolean).join(': ') || 'Unknown scraper error';
      process.stdout.write(JSON.stringify({ type: 'ERROR', error: errMsg }) + '\n');
    }
  } catch (e) {
    process.stdout.write(JSON.stringify({ type: 'ERROR', error: e.message || String(e) }) + '\n');
  }

  process.exit(0);
}

main().catch((e) => {
  process.stdout.write(JSON.stringify({ type: 'ERROR', error: e.message || String(e) }) + '\n');
  process.exit(1);
});
