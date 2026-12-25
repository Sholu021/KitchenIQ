// Capture the actual product UI against local synthetic API fixtures only.
// Run after building the app, while "npm run start -- --hostname 127.0.0.1" is running.
// Requires @playwright/test (same package installed by the browser CI workflow).
import { chromium } from '@playwright/test';
import { mkdir } from 'node:fs/promises';

const base = 'http://127.0.0.1:3000';
const out = new URL('../public/product-screenshots/', import.meta.url);
await mkdir(out, { recursive: true });

const category = (id, name) => ({id, name});
const product = (id, name, unit, stock, reorder, cost, cat) => ({
  id, name, sku: `DEMO-${id}`, unit, current_stock: stock, reorder_level: reorder,
  cost_price: cost, selling_price: cost, is_active: true, is_finished_product: false, category: cat,
});
const dairy = category(1, 'Dairy');
const coffee = category(2, 'Beverages');
const vegetables = category(3, 'Vegetables');
const pantry = category(4, 'Pantry');
const products = [
  product(1, 'Whole Milk', 'L', 12, 5, 60, dairy),
  product(2, 'Coffee Beans', 'kg', 4, 2, 650, coffee),
  product(3, 'Tomatoes', 'kg', 2, 4, 40, vegetables),
  product(4, 'Paneer', 'kg', 5, 2, 350, dairy),
  product(5, 'Sandwich Bread', 'pcs', 24, 10, 4, pantry),
  product(6, 'Chocolate Syrup', 'L', 1.5, 1, 250, pantry),
];
const ing = (id, productId, quantity) => ({id, quantity_required: quantity, product: products[productId - 1]});
const recipes = [
  {id:1, name:'Cold Coffee', description:'Chilled milk and freshly brewed coffee.', cost_price:29.75, selling_price:120, yield_quantity:1, yield_unit:'glass', ingredients:[ing(1,1,0.25),ing(2,2,0.015),ing(3,6,0.02)]},
  {id:2, name:'Paneer Sandwich', description:'Grilled bread with paneer and tomatoes.', cost_price:38.75, selling_price:140, yield_quantity:1,yield_unit:'portion',ingredients:[ing(4,5,2),ing(5,4,0.085),ing(6,3,0.025)]},
  {id:3, name:'Cappuccino', description:'Espresso with steamed milk.',cost_price:23.7,selling_price:110,yield_quantity:1,yield_unit:'cup',ingredients:[ing(7,1,0.2),ing(8,2,0.018)]},
];

const browser = await chromium.launch({
  ...(process.env.SCREENSHOT_CHROMIUM_PATH ? { executablePath: process.env.SCREENSHOT_CHROMIUM_PATH } : {}),
});
try {
  const page = await browser.newPage({viewport:{width:1440,height:900}, deviceScaleFactor:1, locale:'en-IN', timezoneId:'Asia/Kolkata'});
  // The only browser-visible network destination is the local test frontend.
  // Every API call is intercepted before reaching the Next.js rewrite.
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin !== base) return route.abort();
    if (!url.pathname.startsWith('/api/v1/')) return route.continue();
    const path = url.pathname.replace(/\/+$/, '');
    let body = [];
    let status = 200;
    if (path.endsWith('/auth/me')) { status=401; body={detail:'Not authenticated'}; }
    else if (path.endsWith('/auth/demo')) body={role:'Owner', organization_id:987654, user_name:'Sample Owner'};
    else if (path.endsWith('/auth/organization')) body={name:'KitchenIQ Sample Café', subscription_tier:'Free'};
    else if (path.endsWith('/products')) body={items:products,total:products.length};
    else if (path.endsWith('/products/categories')) body=[dairy,coffee,vegetables,pantry];
    else if (path.endsWith('/recipes')) body=recipes;
    else if (path.endsWith('/batches/value')) body={total_inventory_value:5621};
    else if (path.endsWith('/batches/alerts')) body={expired:[], expiring_7:[], expiring_30:[]};
    else if (path.endsWith('/analytics/inventory-health')) body={health_score:83};
    else if (path.endsWith('/dashboard/ai-insights')) body={count:2,insights:[{title:'STOCK PLANNING',message:'Review tomato purchases before the next lunch service.'},{title:'INGREDIENT COST',message:'Review milk cost when the next delivery arrives.'}]};
    else if (path.endsWith('/dashboard/profit-summary')) body={today:{revenue:4200},month:{revenue:58000}};
    return route.fulfill({status, contentType:'application/json', body:JSON.stringify(body)});
  });
  await page.goto(base + '/login');
  await page.getByRole('button',{name:/explore demo account/i}).click();
  await page.waitForURL('**/dashboard');
  await page.getByRole('link',{name:'Inventory & Batches'}).click();
  await page.getByRole('heading',{name:/Inventory/}).waitFor();
  await page.getByText('Whole Milk',{exact:true}).first().waitFor();
  await page.screenshot({path:new URL('inventory.png',out).pathname,animations:'disabled'});
  await page.getByRole('link',{name:'Recipes',exact:true}).click();
  await page.getByRole('heading',{name:'Recipe Book & Margins'}).waitFor();
  await page.getByText('Cold Coffee',{exact:true}).waitFor();
  await page.screenshot({path:new URL('recipes.png',out).pathname,animations:'disabled'});
} finally {
  await browser.close();
}
