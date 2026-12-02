"""WSGI integration tests; default SQLite, optional isolated PostgreSQL schema."""
import io, os, tempfile, unittest, re, json, time, hashlib, hmac
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from db import initialize, transaction, new_id, password_hash, now
from commerce import checkout, cart_items, cart_quote, update_cart, BusinessError
from dsa import ProductTrie, merge_sort
from payments import verified_event, process_event, create_hosted_session
from app import application

class Client:
    def __init__(self): self.cookie=''; self.csrf=''; self.status=0; self.headers={}; self.text=''
    def call(self,path,method='GET',fields=None,csrf=True,raw=None,headers=None):
        p=urlsplit(path); data=raw if raw is not None else (urlencode({**(fields or {}),**({'csrf':self.csrf} if csrf else {})}).encode() if method=='POST' else b'')
        env={'REQUEST_METHOD':method,'PATH_INFO':p.path,'QUERY_STRING':p.query,'CONTENT_LENGTH':str(len(data)), 'CONTENT_TYPE':'application/x-www-form-urlencoded','wsgi.input':io.BytesIO(data),'HTTP_COOKIE':self.cookie,'REMOTE_ADDR':'127.0.0.1'}
        env.update(headers or {})
        def start(status,head): self.status=int(status.split()[0]); self.headers=dict(head)
        self.text=b''.join(application(env,start)).decode()
        if 'Set-Cookie' in self.headers: self.cookie=self.headers['Set-Cookie'].split(';')[0]
        match=re.search(r'name="csrf" value="([^"]+)"',self.text)
        if match: self.csrf=match.group(1)
        return self
    def get(self,path): return self.call(path)
    def post(self,path,**fields): return self.call(path,'POST',fields)
    def signup(self,email):
        assert self.get('/register').status==200
        assert self.post('/register',email=email,password='CustomerPass123!').status==200
        code=re.search(r'Demo verification code: (\d{6})',self.text).group(1)
        assert self.post('/verify',email=email,code=code).status==303
        assert self.get('/').status==200
        return self
    def signin(self,email,password):
        self.get('/login'); assert self.post('/login',email=email,password=password).status==303
        self.get('/'); return self
    def order_form(self):
        assert self.get('/cart').status==200
        result={k:re.search('name="'+k+'" value="([^"]+)"',self.text).group(1) for k in ('request_id','quote')}
        return {**result,'address':'House 10 Main Road Karachi','phone':'03001234567','method':'cod'}

class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        test_dsn=os.getenv('HASHMI_TEST_POSTGRES_DSN','')
        url=''
        if test_dsn:
            import psycopg
            from psycopg import sql
            from psycopg.conninfo import make_conninfo
            schema='hashmi_test_'+new_id()
            # Never reset or truncate application tables. Use a fresh, isolated schema.
            with psycopg.connect(test_dsn, autocommit=True) as connection:
                connection.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
            def drop_schema():
                with psycopg.connect(test_dsn, autocommit=True) as connection:
                    connection.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
            self.addCleanup(drop_schema)
            url=make_conninfo(test_dsn, options='-c search_path='+schema)
        self.env=patch.dict(os.environ,{'DB_PATH':str(Path(self.tmp.name)/'test.db'),'DATABASE_URL':url,'ADMIN_EMAIL':'admin@test.example','ADMIN_PASSWORD':'AdminTestPassword!','DEMO_MODE':'1','STRIPE_SECRET_KEY':'','STRIPE_WEBHOOK_SECRET':'','PUBLIC_BASE_URL':'','SMTP_HOST':''})
        self.env.start()
        self.addCleanup(self.env.stop)
        initialize()
    def customer(self,n='one'): return Client().signup(n+'@test.example')
    def admin(self): return Client().signin('admin@test.example','AdminTestPassword!')
    def product(self,pid='branch-1-1'):
        with transaction() as db: return dict(db.one('SELECT * FROM products WHERE id=?',pid))
    def order(self):
        with transaction() as db: return dict(db.one('SELECT * FROM orders ORDER BY created DESC LIMIT 1'))
    def test_storefront_catalog_and_dsa(self):
        c=Client(); self.assertEqual(c.get('/health').status,200); self.assertEqual(c.get('/').status,200); self.assertIn('Basmati Rice',c.text)
        self.assertEqual(c.get('/?q=basm&sort=price-low').status,200); self.assertIn('Basmati Rice',c.text); self.assertNotIn('Farm Eggs',c.text)
        self.assertEqual(c.get('/?branch=branch-3').status,200); self.assertIn('Running Sneakers',c.text); self.assertNotIn('Fresh Milk',c.text)
        self.assertEqual(c.get('/product/branch-1-1').status,200)
        trie=ProductTrie(); trie.insert('Rice','a'); trie.insert('Ripe','b'); self.assertEqual(trie.search('ri'),{'a','b'}); self.assertEqual(merge_sort([('a',2),('b',1),('c',2)],lambda x:x[1]),[('b',1),('a',2),('c',2)])
    def test_auth_otp_and_authorization(self):
        c=Client(); self.assertEqual(c.get('/admin').status,403); c.get('/register'); old_cookie=c.cookie
        self.assertEqual(c.post('/register',email='new@test.example',password='Password123!').status,200); code=re.search(r'Demo verification code: (\d{6})',c.text).group(1)
        bad='000000' if code!='000000' else '111111'
        self.assertEqual(c.post('/verify',email='new@test.example',code=bad).status,400)
        with transaction() as db: self.assertEqual(db.one('SELECT attempts FROM otp WHERE email=?','new@test.example')['attempts'],1)
        self.assertEqual(c.post('/verify',email='new@test.example',code=code).status,303); self.assertNotEqual(c.cookie,old_cookie); c.get('/')
        self.assertEqual(c.get('/admin').status,403); self.assertEqual(c.post('/admin/product/toggle',id='branch-1-1').status,403)
        self.assertEqual(c.call('/cart/add','POST',{'id':'branch-1-1','qty':'1'},csrf=False).status,403)
        self.assertEqual(c.post('/logout').status,303); self.assertEqual(c.get('/cart').status,403)
    def test_cod_checkout_idempotency_and_fulfillment(self):
        c=self.customer(); before=self.product()['stock']; self.assertEqual(c.post('/cart/add',id='branch-1-1',qty='2').status,303)
        fields=c.order_form(); self.assertEqual(c.post('/checkout',**fields).status,303); self.assertEqual(self.product()['stock'],before-2)
        o=self.order(); self.assertEqual(o['total'],960); self.assertEqual(o['payment'],'due'); self.assertEqual(c.post('/checkout',**fields).status,303)
        self.assertEqual(self.product()['stock'],before-2)
        with transaction() as db: self.assertEqual(db.one('SELECT COUNT(*) AS n FROM orders')['n'],1)
        self.assertEqual(c.get('/orders').status,200); self.assertIn('Basmati Rice',c.text)
        a=self.admin(); self.assertEqual(a.get('/admin?tab=orders').status,200)
        for status in ('packed','shipped','delivered'): self.assertEqual(a.post('/admin/order',id=o['id'],status=status).status,303)
        self.assertEqual(self.order()['payment'],'paid'); self.assertIsNotNone(self.order()['paid_at']); self.assertEqual(a.get('/admin').status,200); self.assertIn('Rs 960',a.text)
        self.assertEqual(a.post('/admin/order',id=o['id'],status='cancelled').status,400)
    def test_insufficient_stock_rolls_back_entire_order(self):
        c=self.customer(); c.post('/cart/add',id='branch-1-1',qty='2'); c.post('/cart/add',id='branch-1-2',qty='3'); fields=c.order_form()
        with transaction(True) as db: db.execute('UPDATE products SET stock=0 WHERE id=?','branch-1-2')
        before=self.product()['stock']; self.assertEqual(c.post('/checkout',**fields).status,400); self.assertIn('Insufficient stock',c.text); self.assertEqual(self.product()['stock'],before)
        with transaction() as db: self.assertEqual(db.one('SELECT COUNT(*) AS n FROM orders')['n'],0); self.assertEqual(db.one('SELECT COUNT(*) AS n FROM cart')['n'],2)
    def test_price_change_and_admin_crud(self):
        c=self.customer(); c.post('/cart/add',id='branch-1-1',qty='1'); fields=c.order_form(); a=self.admin(); self.assertEqual(a.get('/admin?tab=inventory').status,200)
        p=self.product(); edit={'id':p['id'],'version':str(p['version']),'name':p['name'],'category':p['category'],'branch':p['branch_id'],'price':'599','stock':str(p['stock']),'icon':p['icon']}
        self.assertEqual(a.post('/admin/product',**edit).status,303); self.assertEqual(c.post('/checkout',**fields).status,400); self.assertIn('prices changed',c.text)
        self.assertEqual(a.post('/admin/product',**edit).status,409); self.assertEqual(a.get('/admin?tab=branches').status,200)
        self.assertEqual(a.post('/admin/branch',name='Electronics').status,303)
        with transaction() as db: bid=db.one('SELECT id FROM branches WHERE name=?','Electronics')['id']
        self.assertEqual(a.post('/admin/product',name='USB Cable',category='Accessories',branch=bid,price='350',stock='10',icon='🔌').status,303)
        with transaction() as db: pid=db.one('SELECT id FROM products WHERE name=?','USB Cable')['id']
        self.assertIn('USB Cable',c.get('/?q=usb').text); self.assertEqual(a.post('/admin/product/toggle',id=pid).status,303); self.assertNotIn('USB Cable',c.get('/?q=usb').text)
        self.assertEqual(a.post('/admin/product/toggle',id=pid).status,303); self.assertEqual(a.post('/admin/branch/toggle',id=bid).status,303); self.assertNotIn('USB Cable',c.get('/?q=usb').text)
        self.assertEqual(a.get('/admin?tab=activity').status,200)
    def test_demo_card_decline_then_success_cancel(self):
        c=self.customer(); before=self.product()['stock']; c.post('/cart/add',id='branch-1-1',qty='3'); f=c.order_form(); f['method']='card_demo'; f['demo_result']='decline'
        self.assertEqual(c.post('/checkout',**f).status,400); self.assertEqual(self.product()['stock'],before)
        f['demo_result']='success'; self.assertEqual(c.post('/checkout',**f).status,303); self.assertEqual(self.order()['payment'],'simulated'); self.assertEqual(self.product()['stock'],before-3)
        a=self.admin(); oid=self.order()['id']; self.assertEqual(a.post('/admin/order',id=oid,status='cancelled').status,303); self.assertEqual(self.product()['stock'],before); self.assertEqual(self.order()['payment'],'simulation_void')
        self.assertEqual(a.post('/admin/order',id=oid,status='cancelled').status,400); self.assertEqual(self.product()['stock'],before)
    def test_concurrent_checkout_no_overselling(self):
        with transaction(True) as db:
            db.execute('UPDATE products SET stock=1 WHERE id=?','branch-1-1'); users=[]
            for i in range(2):
                u=new_id(); users.append(u); db.execute('INSERT INTO users VALUES(?,?,?,?,1,?)',u,f'concurrent{i}@example.com',password_hash('TestPass123!'),'customer',now()); update_cart(db,u,'branch-1-1',1)
        def attempt(user):
            try:
                with transaction(True) as db: return checkout(db,user,new_id(),cart_quote(cart_items(db,user)),'Main Street Karachi','03001234567','cod')['id']
            except BusinessError: return None
        with ThreadPoolExecutor(max_workers=2) as pool: result=list(pool.map(attempt,users))
        self.assertEqual(sum(x is not None for x in result),1); self.assertEqual(self.product()['stock'],0)
        with transaction() as db: self.assertEqual(db.one('SELECT COUNT(*) AS n FROM orders')['n'],1)
    def test_hosted_webhook_signature_and_idempotency(self):
        c=self.customer(); c.post('/cart/add',id='branch-1-1',qty='1'); f=c.order_form(); f['method']='card_hosted'
        with patch.dict(os.environ,{'STRIPE_SECRET_KEY':'sk_test_example','STRIPE_WEBHOOK_SECRET':'whsec_example','PUBLIC_BASE_URL':'https://store.example.com'}):
            with patch('payments._stripe_api',return_value={'id':'cs_test_example','url':'https://checkout.stripe.com/c/pay/test'}):
                self.assertEqual(c.post('/checkout',**f).status,303); self.assertEqual(c.headers['Location'],'https://checkout.stripe.com/c/pay/test')
            o=self.order(); self.assertEqual(o['payment'],'pending'); self.assertEqual(o['status'],'awaiting_payment')
            obj={'id':'cs_test_example','metadata':{'order_id':o['id']},'client_reference_id':o['id'],'currency':'pkr','amount_total':o['total']*100,'payment_status':'paid'}
            payload=json.dumps({'id':'evt_test_1','type':'checkout.session.completed','data':{'object':obj}}).encode(); ts=int(time.time()); sig=hmac.new(b'whsec_example',str(ts).encode()+b'.'+payload,hashlib.sha256).hexdigest()
            self.assertEqual(c.call('/webhooks/stripe','POST',raw=payload,headers={'HTTP_STRIPE_SIGNATURE':f't={ts},v1=invalid'}).status,400)
            self.assertEqual(self.order()['payment'],'pending')
            for _ in range(2): self.assertEqual(c.call('/webhooks/stripe','POST',raw=payload,headers={'HTTP_STRIPE_SIGNATURE':f't={ts},v1={sig}'}).status,200)
            self.assertEqual(self.order()['payment'],'paid'); self.assertEqual(self.order()['status'],'placed')
            with transaction() as db: self.assertEqual(db.one('SELECT COUNT(*) AS n FROM webhook_events')['n'],1)

if __name__=='__main__': unittest.main()
