import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';

const TARGET_COUNTRIES = new Set([
  'US','AT','BE','BG','HR','CY','CZ','DK','EE','FI','FR','DE','GR','HU','IE',
  'IT','LV','LT','LU','MT','NL','PL','PT','RO','SK','SI','ES','SE'
]);
const MIN_POPULATION = 5000;
const OUTPUT = path.resolve('data/cities-us-eu.json');

const FALLBACK_CITIES = [
  ['New York','US','NY',8800000],['Los Angeles','US','CA',3900000],['Chicago','US','IL',2700000],
  ['Houston','US','TX',2300000],['Phoenix','US','AZ',1600000],['Philadelphia','US','PA',1550000],
  ['San Antonio','US','TX',1500000],['San Diego','US','CA',1400000],['Dallas','US','TX',1300000],
  ['San Jose','US','CA',1000000],['Austin','US','TX',980000],['Jacksonville','US','FL',950000],
  ['Fort Worth','US','TX',950000],['Columbus','US','OH',900000],['Indianapolis','US','IN',880000],
  ['Charlotte','US','NC',870000],['Seattle','US','WA',750000],['Denver','US','CO',720000],
  ['Boston','US','MA',650000],['Portland','US','OR',640000],['Miami','US','FL',440000],
  ['Paris','FR','',2148000],['Berlin','DE','',3769000],
  ['Madrid','ES','',3266000],['Rome','IT','',2872800],['Barcelona','ES','',1620343],
  ['Vienna','AT','',1911728],['Amsterdam','NL','',872757],['Brussels','BE','',1850000],
  ['Warsaw','PL','',1793579],['Lisbon','PT','',505526],['Prague','CZ','',1309000],
  ['Budapest','HU','',1752286],['Bucharest','RO','',1883425],['Sofia','BG','',1238438],
  ['Athens','GR','',664046],['Copenhagen','DK','',794128],['Stockholm','SE','',975904],
  ['Helsinki','FI','',658864],['Dublin','IE','',554554],['Luxembourg','LU','',132780],
  ['Ljubljana','SI','',293218],['Zagreb','HR','',767131],['Bratislava','SK','',437725],
  ['Nicosia','CY','',200452],['Valletta','MT','',6444],['Tallinn','EE','',438341],
  ['Riga','LV','',614618],['Vilnius','LT','',544386]
];

async function buildFromGeoNames() {
  const tempDir = await fs.mkdtemp(path.join(os.tmpdir(), 'estate-reach-geonames-'));
  try {
    const zipPath = path.join(tempDir, 'cities5000.zip');
    const response = await fetch('https://download.geonames.org/export/dump/cities5000.zip');
    if (!response.ok) throw new Error(`GeoNames download failed: HTTP ${response.status}`);
    await fs.writeFile(zipPath, Buffer.from(await response.arrayBuffer()));
    execFileSync('unzip', ['-q', zipPath, 'cities5000.txt', '-d', tempDir]);

    const text = await fs.readFile(path.join(tempDir, 'cities5000.txt'), 'utf8');
  const cities = [];
    for (const line of text.split(/\r?\n/)) {
      if (!line) continue;
      const col = line.split('\t');
      const country = col[8];
      const population = Number(col[14]) || 0;
      if (!TARGET_COUNTRIES.has(country) || population < MIN_POPULATION) continue;
      cities.push({
        name: col[1], country_code: country, state_code: country === 'US' ? col[10] : '',
        admin1: col[10] || '', population
      });
    }
    return cities;
  } finally {
    await fs.rm(tempDir, { recursive: true, force: true });
  }
}

let cities;
try {
  cities = await buildFromGeoNames();
  cities.sort((a, b) => a.country_code.localeCompare(b.country_code) ||
    (a.state_code || a.admin1).localeCompare(b.state_code || b.admin1) ||
    b.population - a.population || a.name.localeCompare(b.name));
  console.log(`Wrote ${cities.length} GeoNames cities with population >= ${MIN_POPULATION}`);
} catch (error) {
  cities = FALLBACK_CITIES.map(([name, country_code, state_code, population]) => ({
    name, country_code, state_code, admin1: state_code, population
  }));
  console.warn(`GeoNames unavailable (${error.message}); using bundled fallback cities.`);
}

await fs.mkdir(path.dirname(OUTPUT), { recursive: true });
await fs.writeFile(OUTPUT, `${JSON.stringify(cities, null, 2)}\n`);
