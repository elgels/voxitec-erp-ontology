"""
generate_data.py - Fake ERP datasets for the Voxitec Business Ontology Engine POC.

Business: a grocery WHOLESALE DISTRIBUTOR (B2B). It buys food and household goods
from suppliers, stocks them in its own warehouses, and sells them by the case to
supermarket chains and independent grocers. All products are sold by the case,
so standard_cost, list_price and order-line prices are all per case. Orders are
delivered to the customer's address.

Creates five related CSV files in data/raw:
    customers.csv, suppliers.csv, products.csv,
    sales_orders.csv, sales_order_items.csv

products.csv has a warehouse_id and customers.csv / sales_orders.csv have a
sales_rep_id. There is no warehouses.csv or sales_reps.csv yet; the IDs used are
listed in WAREHOUSES and make_sales_reps() below so those files can be added later.

By default the data is clean: every ID is unique, every foreign key points to an
existing record, and order totals add up.

Usage:
    python scripts/generate_data.py   # clean data, seed 42, written to data/raw
    python scripts/generate_data.py --customers 100 --orders 5000 --seed 7

Requires:  pip install faker pandas
"""

import argparse
import random
import re
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
from faker import Faker

# --------------------------------------------------------------------------
# Reference data
# --------------------------------------------------------------------------

# locale -> (country name, share of records, sales-tax rate on non-food items)
LOCALES = {
    "en_US": ("United States", 0.55, 0.07),
    "en_CA": ("Canada", 0.15, 0.13),
    "en_GB": ("United Kingdom", 0.15, 0.20),
    "en_AU": ("Australia", 0.15, 0.10),
}

# customer segment -> (share, order-frequency weight, case-quantity multiplier,
#                      credit-limit range, payment terms, volume rebate %)
SEGMENTS = {
    "National Chain": (0.10, 8, 3.0, (250_000, 1_000_000), ["Net 30", "Net 45", "Net 60"], 3.0),
    "Regional Chain": (0.30, 3, 1.5, (50_000, 250_000), ["Net 15", "Net 30"], 1.5),
    "Independent Grocer": (0.60, 1, 0.6, (5_000, 50_000), ["Net 15", "Due on receipt"], 0.0),
}
TERMS_DAYS = {"Due on receipt": 0, "Net 15": 15, "Net 30": 30, "Net 45": 45, "Net 60": 60}
CONTACT_TITLES = ["Purchasing Manager", "Category Buyer", "Procurement Director",
                  "Owner", "Supply Chain Manager", "Head of Buying"]
PAYMENT_METHODS = ["Bank Transfer", "Invoice", "EFT", "Credit Card"]


# The wholesaler's own distribution centres (no warehouses.csv yet).
# warehouse_id -> (name, storage types it can hold)
WAREHOUSES = {
    "WH-01": ("Central Dry Goods DC", ["Ambient"]),
    "WH-02": ("Eastern Dry Goods DC", ["Ambient"]),
    "WH-03": ("Cold Chain DC", ["Chilled"]),
    "WH-04": ("Frozen Foods DC", ["Frozen"]),
}

GROCER_WORDS_1 = ["Fresh", "Green", "Sun", "Valley", "Harvest", "Golden", "Prime", "Family", "Corner",
                  "Daily", "Metro", "Hometown", "Country", "Village", "Market", "Fair", "Best", "City"]
GROCER_WORDS_2 = ["Market", "Foods", "Grocers", "Basket", "Pantry", "Mart", "Supermarkets",
                  "Food Stores", "Fresh Market", "Grocery"]
BRAND_WORDS_1 = ["Golden", "Valley", "Sunny", "Green", "Harvest", "Blue", "Meadow", "Prairie",
                 "Coastal", "Maple", "Silver", "Northern", "Pure", "Simply", "Farmhouse",
                 "Hilltop", "Riverside", "Oak", "Clear", "Wild", "Orchard", "Highland"]
BRAND_WORDS_2 = ["Farms", "Fields", "Kitchen", "Acres", "Creek", "Grove", "Ridge", "Choice",
                 "Select", "Springs", "Valley", "Home", "Naturals", "Pantry"]
SUPPLIER_SUFFIXES = ["Foods Inc.", "Food Group", "Brands Ltd.", "Co.", "Products Inc.", "Holdings"]

# category -> (SKU prefix, storage, shelf-life range days, units-per-case options,
#              [(item, pack size, retail unit price), ...])
CATALOG = {
    "Produce": ("PRO", "Chilled", (5, 21), [6, 8, 12], [
        ("Gala Apples", "3 lb bag", 4.99), ("Baby Spinach", "5 oz", 3.49),
        ("Carrots", "2 lb bag", 2.29), ("Avocados", "4 ct", 4.99), ("Strawberries", "1 lb", 3.99),
        ("Romaine Hearts", "3 ct", 3.79), ("Cherry Tomatoes", "1 pint", 3.29),
        ("Russet Potatoes", "5 lb bag", 4.49), ("Yellow Onions", "3 lb bag", 3.49)]),
    "Dairy & Eggs": ("DAI", "Chilled", (14, 60), [6, 12], [
        ("Whole Milk", "1 gal", 4.29), ("2% Reduced Fat Milk", "half gal", 2.99),
        ("Greek Yogurt", "32 oz", 5.99), ("Cheddar Cheese", "8 oz", 3.99),
        ("Salted Butter", "1 lb", 5.49), ("Large Eggs", "12 ct", 3.99),
        ("Cream Cheese", "8 oz", 2.79), ("Sour Cream", "16 oz", 2.49)]),
    "Bakery": ("BAK", "Ambient", (4, 10), [8, 12], [
        ("Sandwich Bread", "20 oz", 3.49), ("Plain Bagels", "6 ct", 3.99),
        ("Butter Croissants", "4 ct", 4.99), ("Flour Tortillas", "10 ct", 3.29),
        ("Hamburger Buns", "8 ct", 2.99), ("Blueberry Muffins", "4 ct", 4.49)]),
    "Meat & Seafood": ("MEA", "Chilled", (3, 10), [6, 10, 12], [
        ("Chicken Breast", "1.5 lb", 7.99), ("Ground Beef 80/20", "1 lb", 5.99),
        ("Pork Chops", "1 lb", 5.49), ("Atlantic Salmon Fillet", "12 oz", 9.99),
        ("Smoked Bacon", "12 oz", 6.49), ("Sliced Turkey Breast", "9 oz", 5.29)]),
    "Frozen": ("FRZ", "Frozen", (180, 540), [8, 12], [
        ("Pepperoni Pizza", "20 oz", 6.99), ("Mixed Vegetables", "16 oz", 2.49),
        ("Vanilla Ice Cream", "1.5 qt", 4.99), ("Fish Sticks", "24 oz", 6.49),
        ("Crinkle Cut Fries", "32 oz", 3.99), ("Frozen Mixed Berries", "16 oz", 4.49)]),
    "Beverages": ("BEV", "Ambient", (180, 720), [6, 12, 24], [
        ("Sparkling Water", "12 x 12 oz", 5.49), ("Cola", "2 L", 2.49),
        ("Spring Water", "24 x 16.9 oz", 5.99), ("Whole Bean Coffee", "12 oz", 9.99),
        ("Green Tea", "20 ct", 3.49), ("Sports Drink", "28 oz", 1.79)]),
    "Pantry": ("PAN", "Ambient", (365, 900), [12, 24], [
        ("Spaghetti", "16 oz", 1.79), ("Long Grain Rice", "2 lb", 2.99),
        ("Creamy Peanut Butter", "16 oz", 3.49), ("Crushed Tomatoes", "28 oz", 2.29),
        ("Extra Virgin Olive Oil", "500 ml", 8.99), ("Honey Oat Cereal", "12 oz", 4.29),
        ("Black Beans", "15 oz", 1.29), ("Chicken Broth", "32 oz", 2.79)]),
    "Household": ("HOU", "Ambient", (1095, 1825), [6, 8, 12], [
        ("Paper Towels", "6 rolls", 9.99), ("Dish Soap", "24 oz", 3.49),
        ("Laundry Detergent", "92 oz", 12.99), ("Kitchen Trash Bags", "40 ct", 8.49),
        ("Aluminum Foil", "75 sq ft", 4.99), ("All-Purpose Cleaner", "32 oz", 3.99)]),
    "Personal Care": ("PER", "Ambient", (730, 1095), [6, 12, 24], [
        ("Shampoo", "12 oz", 5.99), ("Fluoride Toothpaste", "4 oz", 3.49),
        ("Body Wash", "18 oz", 6.49), ("Deodorant", "2.6 oz", 4.99),
        ("Liquid Hand Soap", "7.5 oz", 2.49), ("Soft Toothbrushes", "2 ct", 3.99)]),
}
TAXABLE_CATEGORIES = {"Household", "Personal Care"}  # food is tax-exempt in this model
STORAGE_TEXT = {"Ambient": "Store in a cool, dry place.", "Chilled": "Keep refrigerated.",
                "Frozen": "Keep frozen."}

# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def pick_locale():
    names = list(LOCALES)
    return random.choices(names, weights=[LOCALES[n][1] for n in names])[0]


def region(f, loc):
    if loc == "en_US":
        return f.state_abbr(include_territories=False)
    if loc == "en_AU":
        return f.state_abbr()
    if loc == "en_CA":
        return f.province_abbr()
    return f.county()


def street(f):
    """Street address on one line (some UK addresses come with a line break)."""
    return f.street_address().replace("\n", ", ")

# Australian landline area code by state (used when Faker leaves it out)
AU_AREA = {"NSW": "2", "ACT": "2", "VIC": "3", "TAS": "3", "QLD": "4", "SA": "8", "WA": "8", "NT": "8"}


US_STATES = ["AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN", "IA", "KS",
             "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY",
             "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV",
             "WI", "WY", "DC"]


def clean_us_state(state, postcode):
    """Faker can return PW, FM or MH (Palau, Micronesia, Marshall Islands), which are not US states.
    Replace them with a real state chosen from the ZIP code, so no random numbers are drawn."""
    if state in ("PW", "FM", "MH"):
        return US_STATES[int(postcode) % len(US_STATES)]
    return state


def clean_phone(raw, loc, state):
    """Faker phone -> one international format (E.164): + country code + digits, no spaces.
    Extensions (x123) are dropped. No random numbers are drawn, so the rest of the data is unchanged."""
    text = re.split(r"\s*x", raw.lower())[0].replace("(0)", "")
    d = re.sub(r"\D", "", text)
    if loc in ("en_US", "en_CA"):
        d = d[3:] if d.startswith("001") else d
        d = d[1:] if len(d) == 11 and d.startswith("1") else d
        return "+1" + d[-10:]
    if loc == "en_GB":
        d = d[2:] if d.startswith("44") else d
        return "+44" + d.lstrip("0")
    d = d[2:] if d.startswith("61") and len(d) == 11 else d      # en_AU
    d = d.lstrip("0")
    if len(d) == 8:                                               # no area code: add the state's
        d = AU_AREA[state] + d
    return "+61" + d


def clean_postcode(raw, loc):
    """One format per country: Canada 'A1A 1A1', UK as given, US 5 digits, Australia 4 digits (always text)."""
    code = raw.strip().upper()
    if loc == "en_CA":
        code = code.replace(" ", "")
        return code[:3] + " " + code[3:]
    if loc == "en_US":
        return code.zfill(5)
    if loc == "en_AU":
        return code.zfill(4)
    return code


def rand_date(start, end):
    return start + timedelta(days=random.randint(0, max(0, (end - start).days)))


def money(x):
    return round(x + 1e-9, 2)


def unique_name(make, used):
    for _ in range(1000):
        name = make()
        if name not in used:
            used.add(name)
            return name
    raise RuntimeError("could not create a unique name")


def upc_a():
    """12-digit UPC-A barcode with a valid check digit."""
    d = [random.randint(1, 9)] + [random.randint(0, 9) for _ in range(10)]  # no leading 0 (Excel drops it)
    check = (10 - (sum(d[0::2]) * 3 + sum(d[1::2])) % 10) % 10
    return "".join(map(str, d)) + str(check)


def email_for(first, last, domain):
    return f"{first}.{last}@{domain}".lower().replace("'", "").replace(" ", "")


def domain_for(name):
    return "".join(ch for ch in name.split()[0].lower() if ch.isalnum()) + ".com"


# --------------------------------------------------------------------------
# Generators
# --------------------------------------------------------------------------


def make_sales_reps(fake, n=12):
    return [{"sales_rep_id": f"REP-{i:03d}", "sales_rep_name": fake["en_US"].name()}
            for i in range(1, n + 1)]


def make_customers(fake, n, reps):
    rows, used = [], set()
    seg_names = list(SEGMENTS)
    for i in range(1, n + 1):
        loc = pick_locale()
        f = fake[loc]
        seg = random.choices(seg_names, weights=[SEGMENTS[s][0] for s in seg_names])[0]
        _, _, _, (clo, chi), terms, _ = SEGMENTS[seg]
        company = unique_name(lambda: random.choice([
            f"{random.choice(GROCER_WORDS_1)} {random.choice(GROCER_WORDS_2)}",
            f"{f.last_name()}'s {random.choice(['Market', 'Grocery', 'Food Store', 'Fresh Market'])}",
            f"{random.choice(GROCER_WORDS_1)}{random.choice(['Way', 'Mart', 'Save', 'Fresh'])} "
            f"{random.choice(['Supermarkets', 'Foods', 'Stores'])}",
        ]), used)
        first, last = f.first_name(), f.last_name()
        rows.append({
            "customer_id": f"CUST-{i:04d}",
            "company_name": company,
            "customer_segment": seg,
            "contact_first_name": first,
            "contact_last_name": last,
            "contact_title": "Owner" if seg == "Independent Grocer" and random.random() < 0.5
                             else random.choice(CONTACT_TITLES[:5]),
            "email": email_for(first, last, domain_for(company)),
            "phone": f.phone_number(),
            "address": street(f),
            "city": f.city(),
            "state_province": region(f, loc),
            "postal_code": clean_postcode(f.postcode(), loc),
            "country": LOCALES[loc][0],
            "credit_limit": random.randrange(clo, chi + 1, 5_000),
            "payment_terms": random.choice(terms),
            "sales_rep_id": random.choice(reps)["sales_rep_id"],  # account manager (internal use)
            "created_at": rand_date(date(2015, 1, 1), date(2024, 6, 30)).isoformat(),
            "is_active": random.random() < 0.95,
        })
        r = rows[-1]
        if loc == "en_US":
            r["state_province"] = clean_us_state(r["state_province"], r["postal_code"])
        r["phone"] = clean_phone(r["phone"], loc, r["state_province"])
    return pd.DataFrame(rows)


def make_suppliers(fake, n):
    rows, supplier_info, used_names, used_brands = [], {}, set(), set()
    categories = list(CATALOG)
    for i in range(1, n + 1):
        loc = pick_locale()
        f = fake[loc]
        sid = f"SUP-{i:04d}"
        cats = random.sample(categories, k=random.choice([1, 1, 2]))
        brands = [unique_name(lambda: f"{random.choice(BRAND_WORDS_1)} {random.choice(BRAND_WORDS_2)}",
                              used_brands) for _ in range(random.choice([1, 2]))]
        name = unique_name(lambda: f"{brands[0]} {random.choice(SUPPLIER_SUFFIXES)}", used_names)
        supplier_info[sid] = {"categories": cats, "brands": brands}
        perishable = CATALOG[cats[0]][1] != "Ambient" or cats[0] == "Bakery"
        cf, cl = f.first_name(), f.last_name()
        rows.append({
            "supplier_id": sid,
            "supplier_name": name,
            "supplier_contact_name": f"{cf} {cl}",
            "supplier_email": email_for(cf, cl, domain_for(name)),
            "supplier_phone": f.phone_number(),
            "supplier_address": street(f),
            "supplier_city": f.city(),
            "supplier_state_province": region(f, loc),
            "supplier_postal_code": clean_postcode(f.postcode(), loc),
            "supplier_country": LOCALES[loc][0],
            "primary_category": cats[0],
            "supplier_payment_terms": random.choice(["Net 15", "Net 30", "Net 45", "Net 60"]),
            "supplier_lead_time_days": random.randint(1, 4) if perishable else random.randint(5, 21),
            "supplier_rating": round(random.uniform(2.5, 5.0), 1),
            "supplier_is_active": random.random() < 0.92,
            "supplier_created_at": rand_date(date(2012, 1, 1), date(2023, 12, 31)).isoformat(),
        })
        r = rows[-1]
        if loc == "en_US":
            r["supplier_state_province"] = clean_us_state(r["supplier_state_province"], r["supplier_postal_code"])
        r["supplier_phone"] = clean_phone(r["supplier_phone"], loc, r["supplier_state_province"])    
    # make sure every category has at least one supplier
    for cat in categories:
        if not any(cat in s["categories"] for s in supplier_info.values()):
            random.choice(list(supplier_info.values()))["categories"].append(cat)
    return pd.DataFrame(rows), supplier_info


def make_products(n, supplier_info):
    rows, used_names, used_upc = [], set(), set()
    i = 0
    while i < n:
        cat = random.choice(list(CATALOG))
        prefix, storage, (slo, shi), cases, items = CATALOG[cat]
        item, pack, retail = random.choice(items)
        sid = random.choice([s for s, info in supplier_info.items() if cat in info["categories"]])
        brand = random.choice(supplier_info[sid]["brands"])
        name = f"{brand} {item} {pack}"
        if name in used_names:
            continue  # this brand already sells this item - pick again
        used_names.add(name)
        i += 1
        units = random.choice(cases)
        shelf_price = money(retail * random.uniform(0.85, 1.2))  # typical supermarket price per unit
        price = money(shelf_price * units * random.uniform(0.68, 0.80))  # our wholesale price per case
        rows.append({
            "product_id": f"PRD-{i:05d}",
            "sku": f"{prefix}-{random.randint(10000, 99999)}",
            "upc": unique_name(upc_a, used_upc),
            "product_name": name,
            "brand": brand,
            "description": f"{item} by {brand}, {pack}. {units} units per case. {STORAGE_TEXT[storage]}",
            "category": cat,
            "pack_size": pack,
            "units_per_case": units,
            "standard_cost": money(price * random.uniform(0.80, 0.90)),  # planned cost per case paid to the supplier
            "list_price": price,                                     # our catalog price per case
            "currency": "USD",
            "supplier_id": sid,
            "storage_type": storage,
            "warehouse_id": random.choice([w for w, (_, kinds) in WAREHOUSES.items()
                                           if storage in kinds]),
            "shelf_life_days": random.randint(slo, shi),
            "case_weight_kg": round(units * random.uniform(0.2, 1.4), 2),
            "stock_quantity": random.randint(0, 1_500),
            "reorder_level": random.choice([20, 50, 100, 200]),
            "is_active": random.random() < 0.95,
            "created_at": rand_date(date(2015, 1, 1), date(2024, 6, 30)).isoformat(),
        })
    return pd.DataFrame(rows)


def make_orders(n, customers, products, reps, start, end):
    rep_names = {r["sales_rep_id"]: r["sales_rep_name"] for r in reps}
    tax_by_country = {v[0]: v[2] for v in LOCALES.values()}
    cust_recs = customers.to_dict("records")
    weights = [SEGMENTS[c["customer_segment"]][1] for c in cust_recs]
    prod_recs = products[products["is_active"]].to_dict("records")

    # pick customer + date first, then number the orders in date order
    picks = []
    for c in random.choices(cust_recs, weights=weights, k=n):
        first = max(start, date.fromisoformat(c["created_at"]))
        last = end if c["is_active"] else date(2025, 6, 30)  # inactive customers stopped ordering
        picks.append((rand_date(first, last), c))
    picks.sort(key=lambda x: x[0])

    orders, items, item_seq = [], [], 0
    for i, (order_date, c) in enumerate(picks, start=1):
        oid = f"SO-{i:06d}"
        seg = c["customer_segment"]
        qty_mult = SEGMENTS[seg][2]
        required = order_date + timedelta(days=random.randint(1, 5))
        age = (end - order_date).days

        if age <= 2:
            status = random.choice(["Pending", "Processing"])
        elif age <= 5:
            status = random.choice(["Processing", "Shipped"])
        else:
            status = random.choices(["Delivered", "Cancelled"], weights=[96, 4])[0]

        if status in ("Shipped", "Delivered"):
            if random.random() < 0.06:  # late shipment (a business fact, not a data error)
                ship = required + timedelta(days=random.randint(1, 3))
            else:
                ship = max(order_date, required - timedelta(days=random.randint(0, 1)))
            ship_date = ship.isoformat()
        else:
            ship_date = ""

        terms_days = TERMS_DAYS[c["payment_terms"]]
        if status == "Cancelled":
            payment_status = "Voided"
        elif status != "Delivered" or age <= terms_days:
            payment_status = "Unpaid"
        else:
            payment_status = random.choices(["Paid", "Overdue"], weights=[95, 5])[0]

        subtotal, taxable = 0.0, 0.0
        n_lines = random.choices(range(3, 21), weights=[3 if k < 12 else 1 for k in range(3, 21)])[0]
        for line_no, p in enumerate(random.sample(prod_recs, k=n_lines), start=1):
            item_seq += 1
            qty = max(1, round(random.randint(1, 20) * qty_mult))
            disc = random.choices([0, 5, 10], weights=[80, 12, 8])[0]  # promotions
            list_price = p["list_price"]                     # snapshot of the catalog price
            unit_price = money(list_price * (1 - disc / 100))  # net price per case after discount
            line_total = money(qty * unit_price)
            subtotal += line_total
            if p["category"] in TAXABLE_CATEGORIES:
                taxable += line_total
            items.append({
                "order_item_id": f"SOI-{item_seq:07d}",
                "order_id": oid,
                "line_number": line_no,
                "product_id": p["product_id"],
                "quantity": qty,
                "list_price": list_price,
                "discount_pct": disc,
                "discount_amount": money(qty * (list_price - unit_price)),
                "unit_price": unit_price,
                "line_total": line_total,
            })
        subtotal = money(subtotal)
        rebate_pct = SEGMENTS[seg][5]
        rebate = money(subtotal * rebate_pct / 100)  # volume rebate for chains
        tax = money(taxable * (1 - rebate_pct / 100) * tax_by_country[c["country"]])
        shipping = 0.0 if subtotal >= 1_500 else money(random.choice([45, 65, 85]))
        orders.append({
            "order_id": oid,
            "customer_id": c["customer_id"],
            "order_date": order_date.isoformat(),
            "required_date": required.isoformat(),
            "ship_date": ship_date,
            "status": status,
            "sales_rep_id": c["sales_rep_id"],
            "sales_rep_name": rep_names[c["sales_rep_id"]],
            "payment_method": random.choice(PAYMENT_METHODS),
            "payment_terms": c["payment_terms"],
            "payment_status": payment_status,
            "currency": "USD",
            "subtotal": subtotal,
            "rebate_amount": rebate,
            "tax_amount": tax,
            "shipping_cost": shipping,
            "order_total": money(subtotal - rebate + tax + shipping),
            "shipping_address": c["address"],
            "shipping_city": c["city"],
            "shipping_state_province": c["state_province"],
            "shipping_postal_code": c["postal_code"],
            "shipping_country": c["country"],
        })
    return pd.DataFrame(orders), pd.DataFrame(items)


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------


def main():
    ap = argparse.ArgumentParser(description="Generate fake grocery-wholesale ERP datasets.")
    ap.add_argument("--customers", type=int, default=60, help="supermarket chains / grocers")
    ap.add_argument("--suppliers", type=int, default=45)
    ap.add_argument("--products", type=int, default=300)
    ap.add_argument("--orders", type=int, default=3000)
    ap.add_argument("--seed", type=int, default=42, help="same seed = same data every run")
    ap.add_argument("--out", default="data/raw", help="folder for the CSV files")
    args = ap.parse_args()

    random.seed(args.seed)
    Faker.seed(args.seed)
    fake = Faker(list(LOCALES))

    reps = make_sales_reps(fake)
    customers = make_customers(fake, args.customers, reps)
    suppliers, supplier_info = make_suppliers(fake, args.suppliers)
    products = make_products(args.products, supplier_info)
    orders, items = make_orders(args.orders, customers, products, reps,
                                start=date(2024, 1, 1), end=date(2026, 10, 31))

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    files = {"customers.csv": customers, "suppliers.csv": suppliers,
             "products.csv": products, "sales_orders.csv": orders, "sales_order_items.csv": items}
    for name, df in files.items():
        df.to_csv(out / name, index=False)
        print(f"{name:<24} {len(df):>6} rows  {len(df.columns):>3} columns")


if __name__ == "__main__":
    main()
