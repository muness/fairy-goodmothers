// Check the packed retailer catalog with Browser Recipes' own validator and DOM code.
//
//   node recipes/verify-runtime.mjs --runtime <browser-recipes checkout> --jsdom <jsdom package dir>
//
// 1. validateBundle (extension/workflow.js) on recipes/catalog.json: the check the
//    extension runs when the file is imported under Installed library.
// 2. Each Adrianna Papell recipe step goes through executeDom (extension/dom.js), the
//    function the extension injects into the tab. The arguments are built the way
//    runStep in extension/runtime.js builds them. The pages are synthetic fixtures
//    loaded into jsdom. jsdom has no layout, so getClientRects and innerText are
//    approximated: an element counts as rendered unless it or an ancestor is
//    display:none or [hidden]. jsdom applies <style> blocks in the page but loads no
//    external stylesheets and runs no page scripts, so a live tab can differ.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { pathToFileURL, fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';

const { values: args } = parseArgs({ options: { runtime: { type: 'string' }, jsdom: { type: 'string' } } });
if (!args.runtime || !args.jsdom) throw new Error('Usage: node recipes/verify-runtime.mjs --runtime DIR --jsdom DIR');
const here = fileURLToPath(new URL('.', import.meta.url));
const load = path => import(pathToFileURL(join(args.runtime, path)).href);
const { validateBundle } = await load('extension/workflow.js');
const { executeDom } = await load('extension/dom.js');
const { JSDOM, VirtualConsole } = (await import(pathToFileURL(join(args.jsdom, 'lib/api.js')).href)).default;

const catalog = JSON.parse(await readFile(join(here, 'catalog.json'), 'utf8'));
validateBundle(catalog);
console.log(`validateBundle: ok (${catalog.adapters.map(a => `${a.id}: ${a.recipes.map(r => r.id).join(', ')}`).join('; ')})`);

const adapter = catalog.adapters.find(a => a.id === 'adrianna-papell');
const recipe = adapter.recipes.find(r => r.id === 'read-product-metadata');
assert.equal(recipe.effect, 'read');
assert.ok(recipe.steps.every(step => ['read', 'readList'].includes(step.op)), 'read-only steps');

const BLOCK = new Set(['div', 'p', 'td', 'tr', 'table', 'li', 'ul', 'dl', 'dd', 'fieldset', 'legend', 'main',
  'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'section', 'article', 'body']);

async function page(fixture, path) {
  const html = await readFile(join(here, 'fixtures', fixture), 'utf8');
  const dom = new JSDOM(html, { url: adapter.origin + path, virtualConsole: new VirtualConsole() });
  const { window } = dom;
  const rendered = element => {
    for (let node = element; node; node = node.parentElement) {
      if (node.hidden || window.getComputedStyle(node).display === 'none') return false;
    }
    return true;
  };
  function text(node) {
    if (node.nodeType === window.Node.TEXT_NODE) return node.data.replace(/\s+/g, ' ');
    if (node.nodeType !== window.Node.ELEMENT_NODE || ['script', 'style', 'template'].includes(node.localName) ||
        !rendered(node)) return '';
    const inner = [...node.childNodes].map(text).join('');
    return BLOCK.has(node.localName) ? `\n${inner}\n` : inner;
  }
  Object.defineProperty(window.HTMLElement.prototype, 'innerText', {
    configurable: true,
    get() {
      if (!rendered(this)) return this.textContent;
      return text(this).split('\n').map(line => line.replace(/ +/g, ' ').trim()).filter(Boolean).join('\n');
    },
  });
  window.HTMLElement.prototype.getClientRects = function () { return rendered(this) ? [{}] : []; };
  for (const key of ['document', 'location', 'getComputedStyle', 'HTMLElement', 'HTMLAnchorElement', 'KeyboardEvent', 'CSS']) {
    globalThis[key] = window[key];
  }
  return window;
}

// Mirrors runStep: target -> selector; ok results unwrap to the value, failures to the error code.
async function run(window) {
  const outputs = {};
  for (const step of recipe.steps) {
    const result = await executeDom({
      origin: adapter.origin, paths: adapter.paths, identity: adapter.identity, expected: undefined,
      op: step.op, at: step.at, commit: step.commit, gesture: step.gesture,
      selector: step.selector ?? adapter.targets?.[step.target], input: undefined, text: step.text,
      attribute: step.attribute, match: step.match, documentPaths: adapter.documentPaths,
      attributes: step.attributes, minRows: step.minRows, waitMs: step.waitMs,
    });
    if (!result?.ok) return { error: result?.code, failedStep: step.as, outputs };
    outputs[step.as] = result.value;
  }
  return { outputs };
}

const row = (text, attributes = {}) => ({ text, attributes });
const colorPage = {
  title: 'Example Sateen Gown In Blue Multi',
  vendor: [row('Adrianna by Adrianna Papell', { href: `${adapter.origin}/collections/adrianna-by-adrianna-papell` })],
  'style-number': [row('Style Number:\nADAE000000')],
  color: [row('Blue Multi')],
  fit: [row('Standard')],
};
// The store's CSS shows the DESIGN & FIT panel only once its tab has the "active" class.
const openDesignAndFit = window => window.document.querySelector('#tab-description').classList.add('active');
const cases = [
  ['color product as served: store default size, DESIGN & FIT closed', 'adrianna-papell-color-product.html',
    '/products/example-gown-adae000000', null,
    { outputs: { ...colorPage, 'style-number': [], size: [row('0')] } }],
  ['color product, DESIGN & FIT open and size 4 chosen', 'adrianna-papell-color-product.html',
    '/products/example-gown-adae000000',
    window => { openDesignAndFit(window); window.document.querySelector('label[for="o-SIZE-2"]').click(); },
    { outputs: { ...colorPage, size: [row('4')] } }],
  ['parent product without pickers or style table', 'adrianna-papell-parent-product.html', '/products/example-column-gown-ap1e000000', null,
    { outputs: {
      title: 'Example Beaded Column Gown',
      vendor: [row('Adrianna Papell', { href: `${adapter.origin}/collections/brand-adrianna-papell` })],
      'style-number': [], color: [], fit: [], size: [],
    } }],
  ['bot check instead of the product', 'store-challenge.html', '/products/example-gown-adae000000', null,
    { error: 'TARGET_UNAVAILABLE', failedStep: 'title', outputs: {} }],
  ['collection page', 'adrianna-papell-color-product.html', '/collections/dresses', null,
    { error: 'PATH_NOT_ALLOWED', failedStep: 'title', outputs: {} }],
];

let failed = 0;
for (const [name, fixture, path, prepare, expected] of cases) {
  const window = await page(fixture, path);
  prepare?.(window);
  const actual = await run(window);
  window.close();
  try {
    assert.deepEqual(actual, expected);
    console.log(`ok: ${name}`);
  } catch (error) {
    failed += 1;
    console.log(`FAIL: ${name}\n${error.message}`);
  }
}
if (failed) process.exit(1);
