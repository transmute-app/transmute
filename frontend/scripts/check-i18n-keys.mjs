import { readdir, readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const i18nDir = path.resolve(__dirname, '../src/i18n');
const baseLocale = 'en';

function flattenEntries(value, prefix = '') {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    return prefix ? [[prefix, value]] : [];
  }

  return Object.entries(value).flatMap(([key, nestedValue]) => {
    const nextPrefix = prefix ? `${prefix}.${key}` : key;
    return flattenEntries(nestedValue, nextPrefix);
  });
}

async function readLocaleFile(filePath) {
  const content = await readFile(filePath, 'utf8');
  return JSON.parse(content);
}

function formatGroup(label, keys) {
  if (keys.length === 0) {
    return null;
  }

  return [label, ...keys.map((key) => `  - ${key}`)].join('\n');
}

async function main() {
  const files = await readdir(i18nDir);
  const localeFiles = files
    .filter((file) => file.endsWith('.json'))
    .sort((left, right) => left.localeCompare(right));

  const baseFile = `${baseLocale}.json`;
  if (!localeFiles.includes(baseFile)) {
    throw new Error(`Base locale file not found: ${baseFile}`);
  }

  const localeData = await Promise.all(
    localeFiles.map(async (file) => {
      const locale = path.basename(file, '.json');
      const data = await readLocaleFile(path.join(i18nDir, file));
      return { locale, entries: new Map(flattenEntries(data)) };
    }),
  );

  const base = localeData.find(({ locale }) => locale === baseLocale)?.entries;
  if (!base) {
    throw new Error(`Failed to load base locale: ${baseLocale}`);
  }

  // i18next can use more plural forms than English, even when the English
  // message uses the same wording for every count (e.g. converter.downloadAll).
  const counts = [...base]
    .filter(([key, value]) => !key.endsWith('_other') && typeof value === 'string' && value.includes('{{count}}'))
    .map(([key]) => key);
  const mismatches = localeData
    .filter(({ locale }) => locale !== baseLocale)
    .map(({ locale, entries }) => {
      const { pluralCategories } = new Intl.PluralRules(locale).resolvedOptions();
      const variants = new Set(counts.flatMap((key) => pluralCategories.map((category) => `${key}_${category}`)));
      const missing = [...base.keys()].filter((key) => !entries.has(key)).sort();
      const extra = [...entries.keys()].filter((key) => !base.has(key) && !variants.has(key)).sort();
      return { locale, missing, extra };
    })
    .filter(({ missing, extra }) => missing.length > 0 || extra.length > 0);

  if (mismatches.length === 0) {
    console.log(`i18n keys match ${baseFile} across ${localeFiles.length - 1} locale file(s).`);
    return;
  }

  console.error(`Found i18n key mismatches against ${baseFile}:`);
  for (const mismatch of mismatches) {
    const sections = [
      formatGroup('missing keys:', mismatch.missing),
      formatGroup('extra keys:', mismatch.extra),
    ].filter(Boolean);

    console.error(`\n${mismatch.locale}.json`);
    console.error(sections.join('\n'));
  }

  process.exitCode = 1;
}

main().catch((error) => {
  console.error(error instanceof Error ? error.message : error);
  process.exit(1);
});
