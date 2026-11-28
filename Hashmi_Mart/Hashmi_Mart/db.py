"""SQLite for local use, PostgreSQL for persistent deployment."""
import os, sqlite3, secrets, hashlib, hmac
from datetime import datetime, timezone, timedelta
from contextlib import contextmanager

PKT = timezone(timedelta(hours=5))
def now(): return datetime.now(PKT).isoformat(timespec='seconds')
def new_id(): return secrets.token_hex(16)
def token_hash(value): return hashlib.sha256(value.encode()).hexdigest()
def password_hash(value):
    salt = secrets.token_hex(16)
    return salt + ':' + hashlib.pbkdf2_hmac('sha256', value.encode(), bytes.fromhex(salt), 300000).hex()
def password_matches(value, stored):
    try:
        salt, expected = stored.split(':')
        actual = hashlib.pbkdf2_hmac('sha256', value.encode(), bytes.fromhex(salt), 300000).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, AttributeError): return False

class Connection:
    def __init__(self):
        url = os.getenv('DATABASE_URL','')
        self.postgres = bool(url)
        if url:
            import psycopg
            from psycopg.rows import dict_row
            self.conn = psycopg.connect(url.replace('postgres://','postgresql://',1), row_factory=dict_row)
        else:
            self.conn = sqlite3.connect(os.getenv('DB_PATH','hashmi.db'), timeout=20)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute('PRAGMA foreign_keys=ON')
            self.conn.execute('PRAGMA busy_timeout=20000')
    def execute(self, sql, *params):
        return self.conn.execute(sql.replace('?','%s') if self.postgres else sql, params)
    def one(self, sql, *params): return self.execute(sql,*params).fetchone()
    def all(self, sql, *params): return self.execute(sql,*params).fetchall()

@contextmanager
def transaction(write=False):
    db = Connection()
    try:
        if write and not db.postgres: db.execute('BEGIN IMMEDIATE')
        yield db
        db.conn.commit()
    except BaseException:
        db.conn.rollback()
        raise
    finally: db.conn.close()

SCHEMA = [
'''CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,email TEXT UNIQUE NOT NULL,password TEXT NOT NULL,role TEXT NOT NULL CHECK(role IN ('customer','admin')),verified INTEGER NOT NULL DEFAULT 0 CHECK(verified IN (0,1)),created TEXT NOT NULL)''',
'''CREATE TABLE IF NOT EXISTS otp(email TEXT PRIMARY KEY REFERENCES users(email),code_hash TEXT NOT NULL,expires BIGINT NOT NULL,sent BIGINT NOT NULL,attempts INTEGER NOT NULL CHECK(attempts>=0))''',
'''CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user_id TEXT REFERENCES users(id),csrf TEXT NOT NULL,expires BIGINT NOT NULL)''',
'''CREATE TABLE IF NOT EXISTS login_limits(key TEXT PRIMARY KEY,attempts INTEGER NOT NULL,window_start BIGINT NOT NULL)''',
'''CREATE TABLE IF NOT EXISTS branches(id TEXT PRIMARY KEY,name TEXT UNIQUE NOT NULL,active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)))''',
'''CREATE TABLE IF NOT EXISTS products(id TEXT PRIMARY KEY,branch_id TEXT NOT NULL REFERENCES branches(id),name TEXT NOT NULL,category TEXT NOT NULL,price INTEGER NOT NULL CHECK(price>0),stock INTEGER NOT NULL CHECK(stock>=0),icon TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),version INTEGER NOT NULL DEFAULT 0)''',
'''CREATE TABLE IF NOT EXISTS cart(user_id TEXT NOT NULL REFERENCES users(id),product_id TEXT NOT NULL REFERENCES products(id),qty INTEGER NOT NULL CHECK(qty BETWEEN 1 AND 99),PRIMARY KEY(user_id,product_id))''',
'''CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),request_id TEXT NOT NULL,total BIGINT NOT NULL CHECK(total>0),method TEXT NOT NULL CHECK(method IN ('cod','card_demo','card_hosted')),payment TEXT NOT NULL CHECK(payment IN ('due','pending','paid','simulated','void','simulation_void')),status TEXT NOT NULL CHECK(status IN ('awaiting_payment','placed','packed','shipped','delivered','cancelled')),address TEXT NOT NULL,phone TEXT NOT NULL,created TEXT NOT NULL,paid_at TEXT,UNIQUE(user_id,request_id))''',
'''CREATE TABLE IF NOT EXISTS order_items(order_id TEXT NOT NULL REFERENCES orders(id),product_id TEXT NOT NULL REFERENCES products(id),name TEXT NOT NULL,branch TEXT NOT NULL,price INTEGER NOT NULL CHECK(price>0),qty INTEGER NOT NULL CHECK(qty>0),PRIMARY KEY(order_id,product_id))''',
'''CREATE TABLE IF NOT EXISTS audit(id TEXT PRIMARY KEY,actor TEXT NOT NULL,action TEXT NOT NULL,detail TEXT NOT NULL,created TEXT NOT NULL)''',
'''CREATE TABLE IF NOT EXISTS gateway_sessions(order_id TEXT PRIMARY KEY REFERENCES orders(id),session_id TEXT UNIQUE NOT NULL,url TEXT NOT NULL)''',
'''CREATE TABLE IF NOT EXISTS webhook_events(event_id TEXT PRIMARY KEY,created TEXT NOT NULL)''',
'CREATE UNIQUE INDEX IF NOT EXISTS branches_name_ci ON branches(lower(name))',
'CREATE INDEX IF NOT EXISTS products_branch ON products(branch_id,active)',
'CREATE INDEX IF NOT EXISTS orders_user ON orders(user_id,created)',
'CREATE INDEX IF NOT EXISTS orders_created ON orders(created)',
'CREATE INDEX IF NOT EXISTS orders_paid ON orders(paid_at)',
'CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires)',
]
SEED = {
    'Grocery': [('Basmati Rice · 1 kg','Pantry',480,80,'🍚'),('Fresh Milk · 1 L','Dairy',260,45,'🥛'),('Farm Eggs · 12 pack','Dairy',390,60,'🥚'),('Bananas · 1 dozen','Fruit',220,35,'🍌'),('Tomatoes · 1 kg','Vegetables',180,40,'🍅'),('Chicken Breast · 500 g','Meat',650,30,'🍗'),('Cooking Oil · 1 L','Pantry',540,50,'🫗'),('Whole Wheat Bread','Bakery',180,45,'🍞'),('Apples · 1 kg','Fruit',450,35,'🍎'),('Potatoes · 1 kg','Vegetables',130,70,'🥔'),('Orange Juice · 1 L','Beverages',350,30,'🧃'),('Premium Tea · 200 g','Pantry',690,30,'🍵')],
    'Garments': [('Classic Cotton T-shirt','Men',950,30,'👕'),('Denim Jeans','Men',2300,20,'👖'),('Cotton Kurta','Unisex',1700,25,'🧥'),('Everyday Scarf','Women',550,30,'🧣'),('Kids Cotton Shirt','Kids',900,25,'👔'),('Casual Sweatshirt','Unisex',1950,25,'🧥')],
    'Shoes': [('Running Sneakers','Sports',3200,25,'👟'),('Casual Loafers','Men',2700,18,'👞'),('Everyday Sandals','Unisex',1250,40,'🩴'),('School Shoes','Kids',1900,20,'🥾'),('Walking Shoes','Sports',2800,18,'👟'),('Classic Flats','Women',1800,20,'🥿')],
    'Crockery': [('Ceramic Dinner Plate','Dining',450,50,'🍽️'),('Tea Mug','Drinkware',350,60,'☕'),('Glass Set · 6 pcs','Drinkware',1100,25,'🥛'),('Cooking Pot','Kitchen',2400,15,'🍲'),('Serving Bowl','Dining',760,30,'🥣'),('Cutlery Set','Dining',1350,24,'🍴')],
}

def initialize():
    if not os.getenv('DATABASE_URL'):
        # WAL improves read/write coexistence. SQLite is local/demo only on Render's ephemeral disk.
        c=sqlite3.connect(os.getenv('DB_PATH','hashmi.db'),timeout=20); c.execute('PRAGMA journal_mode=WAL'); c.close()
    with transaction(True) as db:
        if db.postgres: db.execute('SELECT pg_advisory_xact_lock(72819461)')
        for sql in SCHEMA: db.execute(sql)
        for i,(branch,items) in enumerate(SEED.items()):
            bid='branch-'+str(i+1)
            db.execute('INSERT INTO branches(id,name) VALUES(?,?) ON CONFLICT(id) DO NOTHING',bid,branch)
            for j,(name,cat,price,stock,icon) in enumerate(items):
                db.execute('INSERT INTO products(id,branch_id,name,category,price,stock,icon) VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING',bid+'-'+str(j+1),bid,name,cat,price,stock,icon)
        admin_email=os.getenv('ADMIN_EMAIL','').strip().lower()
        admin_password=os.getenv('ADMIN_PASSWORD','')
        if admin_email and len(admin_password)>=12:
            existing=db.one('SELECT role FROM users WHERE email=?',admin_email)
            if existing and existing['role']!='admin': raise RuntimeError('Configured admin email already belongs to a customer')
            if not existing: db.execute('INSERT INTO users VALUES(?,?,?,?,1,?)',new_id(),admin_email,password_hash(admin_password),'admin',now())
