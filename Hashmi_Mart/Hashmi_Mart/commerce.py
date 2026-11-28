"""Transactional catalogue, cart, order and inventory business rules."""
import hashlib, json, re, os
from db import new_id, now

class BusinessError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message); self.status = status

def require(condition, message, status=400):
    if not condition: raise BusinessError(message, status)

def whole(value, low, high, label='Number'):
    try: value = int(value)
    except (ValueError, TypeError): raise BusinessError(f'{label} must be a whole number.')
    require(low <= value <= high, f'{label} must be between {low} and {high}.')
    return value

def demo_mode(): return os.getenv('DEMO_MODE','1') == '1'
def card_enabled():
    return bool(os.getenv('STRIPE_SECRET_KEY') and os.getenv('STRIPE_WEBHOOK_SECRET') and os.getenv('PUBLIC_BASE_URL'))

def audit(db, actor, action, detail):
    db.execute('INSERT INTO audit VALUES(?,?,?,?,?)', new_id(), actor, action, detail, now())

def lock_user(db, user):
    require(db.execute('UPDATE users SET verified=verified WHERE id=?',user).rowcount == 1,'Account not found.',403)

def cart_items(db,user):
    return db.all('''SELECT p.*,b.name AS branch,b.active AS branch_active,c.qty FROM cart c
                     JOIN products p ON p.id=c.product_id JOIN branches b ON b.id=p.branch_id
                     WHERE c.user_id=? ORDER BY p.id''',user)

def cart_quote(rows):
    payload=[[r['id'],r['qty'],r['price'],r['branch_id']] for r in rows]
    return hashlib.sha256(json.dumps(payload,separators=(',',':')).encode()).hexdigest()

def update_cart(db,user,pid,qty,increment=False):
    lock_user(db,user)
    p=db.one('SELECT p.*,b.active AS branch_active FROM products p JOIN branches b ON b.id=p.branch_id WHERE p.id=?',pid)
    require(p is not None,'Product not found.',404)
    old=db.one('SELECT qty FROM cart WHERE user_id=? AND product_id=?',user,pid)
    if increment: qty += old['qty'] if old else 0
    if qty == 0:
        db.execute('DELETE FROM cart WHERE user_id=? AND product_id=?',user,pid); return
    require(p['active'] and p['branch_active'] and 1<=qty<=min(99,p['stock']), 'That quantity is not available. Please adjust your cart.')
    db.execute('INSERT INTO cart VALUES(?,?,?) ON CONFLICT(user_id,product_id) DO UPDATE SET qty=excluded.qty',user,pid,qty)

def checkout(db,user,request_id,quote,address,phone,method,demo_result='success'):
    """All inventory and order mutations commit together, or roll back together."""
    lock_user(db,user)
    require(bool(re.fullmatch(r'[a-f0-9]{32}',request_id or '')),'Invalid checkout identifier.')
    previous=db.one('SELECT * FROM orders WHERE user_id=? AND request_id=?',user,request_id)
    if previous: return dict(previous)
    require(8<=len(address)<=300,'Enter a complete delivery address (8–300 characters).')
    require(7<=len(phone)<=24 and bool(re.fullmatch(r'[+0-9 ()-]+',phone)), 'Enter a valid telephone number.')
    allowed={'cod'}
    if demo_mode(): allowed.add('card_demo')
    if card_enabled(): allowed.add('card_hosted')
    require(method in allowed,'That payment method is unavailable.')
    require(method!='card_demo' or demo_result=='success','Simulated card declined. Nothing was charged and stock is unchanged.')
    rows=cart_items(db,user); require(bool(rows),'Your cart is empty.')
    branch_ids={p['branch_id'] for p in rows}
    # Row locking in a consistent order prevents stock races on PostgreSQL.
    # SQLite obtains a database write lock before this function runs.
    for bid in sorted(branch_ids): db.execute('UPDATE branches SET active=active WHERE id=?',bid)
    for row in rows: db.execute('UPDATE products SET stock=stock WHERE id=?',row['id'])
    rows=cart_items(db,user)
    require({p['branch_id'] for p in rows}==branch_ids,'A department changed. Refresh your cart.')
    require(cart_quote(rows)==quote,'Your cart or product prices changed. Review the updated cart before paying.')
    total=0
    for row in rows:
        require(row['active'] and row['branch_active'],row['name']+' is no longer available.')
        result=db.execute('UPDATE products SET stock=stock-?,version=version+1 WHERE id=? AND active=1 AND stock>=?',row['qty'],row['id'],row['qty'])
        require(result.rowcount==1, 'Insufficient stock for '+row['name']+'. No order was placed.')
        total+=row['price']*row['qty']
    oid=new_id(); created=now()
    payment={'cod':'due','card_demo':'simulated','card_hosted':'pending'}[method]
    status='awaiting_payment' if method=='card_hosted' else 'placed'
    db.execute('INSERT INTO orders VALUES(?,?,?,?,?,?,?,?,?,?,?)',oid,user,request_id,total,method,payment,status,address,phone,created,None)
    for row in rows:
        db.execute('INSERT INTO order_items VALUES(?,?,?,?,?,?)',oid,row['id'],row['name'],row['branch'],row['price'],row['qty'])
    db.execute('DELETE FROM cart WHERE user_id=?',user)
    audit(db,user,'order_created',oid)
    return dict(db.one('SELECT * FROM orders WHERE id=?',oid))

def restock(db,oid):
    for row in db.all('SELECT * FROM order_items WHERE order_id=? ORDER BY product_id',oid):
        db.execute('UPDATE products SET stock=stock+?,version=version+1 WHERE id=?',row['qty'],row['product_id'])

TRANSITIONS={'placed':('packed','cancelled'),'packed':('shipped','cancelled'),'shipped':('delivered',)}

def change_order(db,actor,oid,target):
    db.execute('UPDATE orders SET status=status WHERE id=?',oid)
    row=db.one('SELECT * FROM orders WHERE id=?',oid)
    require(row is not None,'Order not found.',404)
    require(target in TRANSITIONS.get(row['status'],()),'Invalid order status transition.')
    payment=row['payment']; paid_at=row['paid_at']
    if target=='cancelled':
        # Never cancel a genuinely paid hosted order without a real refund.
        require(payment!='paid','Paid online orders require a refund workflow. Cancellation is disabled.')
        restock(db,oid)
        payment='simulation_void' if payment=='simulated' else 'void'
    elif target=='delivered' and payment=='due':
        payment='paid'; paid_at=now()
    db.execute('UPDATE orders SET status=?,payment=?,paid_at=? WHERE id=?',target,payment,paid_at,oid)
    audit(db,actor,'order_'+target,oid)

def save_product(db,actor,fields):
    pid=fields.get('id',''); name=fields.get('name','').strip(); category=fields.get('category','').strip()
    bid=fields.get('branch',''); icon=fields.get('icon','').strip() or '🛍️'
    require(1<=len(name)<=100 and 1<=len(category)<=60,'Enter a valid product name and category.')
    require(len(icon)<=12,'Product icon is too long.')
    price=whole(fields.get('price'),1,10_000_000,'Price'); stock=whole(fields.get('stock'),0,1_000_000,'Stock')
    old=db.one('SELECT * FROM products WHERE id=?',pid) if pid else None
    require(not pid or old is not None,'Product not found.',404)
    for branch in sorted({bid,old['branch_id']} if old else {bid}):
        require(db.execute('UPDATE branches SET active=active WHERE id=?',branch).rowcount==1,'Unknown department.')
    if old:
        version=whole(fields.get('version'),0,2**31-1,'Version')
        result=db.execute('UPDATE products SET name=?,category=?,branch_id=?,price=?,stock=?,icon=?,version=version+1 WHERE id=? AND version=?',name,category,bid,price,stock,icon,pid,version)
        require(result.rowcount==1,'Stock or product details changed since this page loaded. Refresh before saving.',409)
    else:
        pid=new_id()
        db.execute('INSERT INTO products(id,branch_id,name,category,price,stock,icon) VALUES(?,?,?,?,?,?,?)',pid,bid,name,category,price,stock,icon)
    audit(db,actor,'product_saved',pid); return pid

def toggle_product(db,actor,pid):
    require(db.execute('UPDATE products SET active=1-active,version=version+1 WHERE id=?',pid).rowcount==1,'Product not found.',404)
    audit(db,actor,'product_toggled',pid)

def save_branch(db,actor,fields):
    bid=fields.get('id',''); name=fields.get('name','').strip()
    if db.postgres: db.execute('SELECT pg_advisory_xact_lock(72819462)')
    require(1<=len(name)<=80,'Enter a department name (1–80 characters).')
    require(db.one('SELECT id FROM branches WHERE lower(name)=lower(?) AND id!=?',name,bid) is None,'A department with that name already exists.')
    if bid:
        require(db.execute('UPDATE branches SET name=? WHERE id=?',name,bid).rowcount==1,'Department not found.',404)
    else:
        bid=new_id(); db.execute('INSERT INTO branches(id,name) VALUES(?,?)',bid,name)
    audit(db,actor,'branch_saved',bid); return bid

def toggle_branch(db,actor,bid):
    require(db.execute('UPDATE branches SET active=1-active WHERE id=?',bid).rowcount==1,'Department not found.',404)
    audit(db,actor,'branch_toggled',bid)
