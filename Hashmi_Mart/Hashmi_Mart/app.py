"""Hashmi Mart: Python WSGI application. Run `python app.py` locally."""
import os, sys, json, hmac, traceback, secrets, time
from datetime import datetime, timedelta
from http.cookies import SimpleCookie, CookieError
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs, urlencode, quote
from wsgiref.simple_server import make_server
from jinja2 import Environment, FileSystemLoader, select_autoescape
from db import initialize, transaction, new_id, PKT
from auth import (get_session, rotate_session, session_cookie, email_normalize,
                  register, verify, resend, login)
from commerce import (BusinessError, require, whole, demo_mode, card_enabled, cart_items,
                      cart_quote, update_cart, checkout, change_order, save_product,
                      toggle_product, save_branch, toggle_branch, TRANSITIONS)
from dsa import search_catalog, daily_totals, best_sellers, fulfillment_queue
from payments import create_hosted_session, verified_event, process_event

ROOT = Path(__file__).resolve().parent
TEMPLATES=Environment(loader=FileSystemLoader(ROOT/'templates'),autoescape=select_autoescape(['html']))
TEMPLATES.filters['money']=lambda n: f'Rs {n:,}'
TEMPLATES.filters['shortid']=lambda s: s[:8].upper()
TEMPLATES.filters['statuslabel']=lambda s: s.replace('_',' ').title()
TEMPLATES.globals['urlencode']=lambda d: urlencode(d)

class Request:
    def __init__(self,environ):
        self.env=environ; self.path=environ.get('PATH_INFO','/'); self.method=environ.get('REQUEST_METHOD','GET').upper()
        self.query={k:v[-1] for k,v in parse_qs(environ.get('QUERY_STRING',''),keep_blank_values=True,max_num_fields=50).items()}
        try:
            cookie=SimpleCookie(); cookie.load(environ.get('HTTP_COOKIE','')); self.token=cookie['hm_session'].value if 'hm_session' in cookie else ''
        except CookieError: self.token=''
        if len(self.token)>100: self.token=''
        self.csrf=''; self.user=None; self.fresh=False; self.form={}
    def body(self,maximum=32768):
        size=whole(self.env.get('CONTENT_LENGTH') or 0,0,maximum,'Request size')
        return self.env['wsgi.input'].read(size)
    def load_form(self):
        require(self.env.get('CONTENT_TYPE','').split(';')[0]=='application/x-www-form-urlencoded','Unsupported form encoding.',415)
        try: self.form={k:v[-1] for k,v in parse_qs(self.body().decode(),keep_blank_values=True,max_num_fields=60).items()}
        except (UnicodeError,ValueError) as exc: raise BusinessError('Invalid form.') from exc
        require(hmac.compare_digest(self.form.get('csrf',''),self.csrf),'Your session changed. Refresh and try again.',403)
    def load_session(self):
        with transaction(True) as db:
            self.token,self.csrf,uid,self.fresh=get_session(db,self.token)
            if self.fresh:
                db.execute('DELETE FROM sessions WHERE expires<=?',int(time.time()))
            self.user=db.one('SELECT id,email,role FROM users WHERE id=? AND verified=1',uid) if uid else None
    def authenticate(self,db,uid=None):
        self.token,self.csrf=rotate_session(db,self.token,uid); self.fresh=True
    def customer(self):
        require(self.user is not None,'Sign in to use this page.',403); return self.user['id']
    def admin(self):
        require(self.user is not None and self.user['role']=='admin','Administrator access required.',403); return self.user['id']

def render(req,template,**ctx):
    return TEMPLATES.get_template(template).render(user=req.user,csrf=req.csrf,demo=demo_mode(),hosted=card_enabled(),path=req.path,notice=req.query.get('notice','')[:300],**ctx)

def reply(req,start,body='',status=200,location=None,ctype='text/html; charset=utf-8',extra=None):
    body=body.encode() if isinstance(body,str) else body
    headers=[('Content-Type',ctype),('Content-Length',str(len(body))),('X-Content-Type-Options','nosniff'),('X-Frame-Options','DENY'),('Referrer-Policy','same-origin'),('Permissions-Policy','camera=(), microphone=(), geolocation=()'),('Content-Security-Policy',"default-src 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; form-action 'self' https://checkout.stripe.com; base-uri 'none'; frame-ancestors 'none'; script-src 'self'"),('Cache-Control','no-store')]
    if req and req.fresh: headers.append(('Set-Cookie',session_cookie(req.token)))
    if location: headers.append(('Location',location))
    if extra: headers+=extra
    start(str(status)+' '+HTTPStatus(status).phrase,headers); return [body]

def redirect(req,start,path,notice=None):
    if notice: path+=('&' if '?' in path else '?')+urlencode({'notice':notice})
    return reply(req,start,status=303,location=path)

def auth_page(req,template,email='',error='',demo_code=None):
    return render(req,'auth.html',mode=template,email=email,error=error,demo_code=demo_code)

def admin_data(tab):
    with transaction() as db:
        branches=db.all('SELECT * FROM branches ORDER BY name')
        products=db.all('SELECT p.*,b.name AS branch FROM products p JOIN branches b ON b.id=p.branch_id ORDER BY b.name,p.name')
        orders=db.all('SELECT o.*,u.email FROM orders o JOIN users u ON u.id=o.user_id ORDER BY o.created,o.id')
        queue=fulfillment_queue(orders)
        valid=[o for o in orders if o['status'] not in ('cancelled','awaiting_payment')]
        paid=[o for o in orders if o['payment']=='paid' and o['paid_at']]
        simulated=[o for o in valid if o['payment']=='simulated']
        today=datetime.now(PKT).date(); dates=[(today-timedelta(days=i)).isoformat() for i in range(6,-1,-1)]; key=today.isoformat()
        sales=daily_totals(valid); payment_totals=daily_totals(paid,'paid_at'); demo_totals=daily_totals(simulated)
        def bars(totals):
            maxval=max(1,*(totals.get(d,0) for d in dates))
            return [{'date':d[5:],'value':totals.get(d,0),'height':max(1,round(totals.get(d,0)*100/maxval))} for d in dates]
        today_orders=[o for o in valid if o['created'][:10]==key]
        top=best_sellers(db.all("SELECT oi.name,SUM(oi.qty) AS units FROM order_items oi JOIN orders o ON o.id=oi.order_id WHERE o.status NOT IN ('cancelled','awaiting_payment') GROUP BY oi.name"))
        items={}
        if tab=='orders':
            for item in db.all('SELECT * FROM order_items ORDER BY order_id,name'):
                items.setdefault(item['order_id'],[]).append(item)
        departments=db.all("SELECT oi.branch,SUM(oi.price*oi.qty) AS value FROM order_items oi JOIN orders o ON o.id=oi.order_id WHERE o.status NOT IN ('cancelled','awaiting_payment') GROUP BY oi.branch ORDER BY value DESC")
        return dict(tab=tab,branches=branches,products=products,orders=orders,queue=list(queue),
                    items=items,transitions=TRANSITIONS,sales_bars=bars(sales),paid_bars=bars(payment_totals),
                    metrics={'sales':sales.get(key,0),'paid':payment_totals.get(key,0),'simulated':demo_totals.get(key,0),
                             'orders':len(today_orders),'open':len(queue),'pending_payment':sum(o['status']=='awaiting_payment' for o in orders),
                             'stock':sum(p['stock'] for p in products if p['active']),'products':sum(p['active'] for p in products)},
                    best=top,low=[p for p in products if p['active'] and p['stock']<=5],departments=departments,
                    history=db.all('SELECT * FROM audit ORDER BY created DESC,id DESC LIMIT 12'),today=key,
                    customer_count=db.one("SELECT COUNT(*) AS n FROM users WHERE role='customer' AND verified=1")['n'])

def get(req,start):
    path=req.path; q=req.query
    if path=='/':
        branch=q.get('branch',''); search=q.get('q','')[:100]; sort=q.get('sort','featured'); available=q.get('available')=='1'
        with transaction() as db:
            branches=db.all('SELECT * FROM branches WHERE active=1 ORDER BY id')
            products=db.all('SELECT p.*,b.name AS branch FROM products p JOIN branches b ON b.id=p.branch_id WHERE p.active=1 AND b.active=1 ORDER BY p.id')
        products=search_catalog([p for p in products if (not branch or p['branch_id']==branch) and (not available or p['stock']>0)],search,sort)
        return reply(req,start,render(req,'shop.html',products=products,branches=branches,branch=branch,search=search,sort=sort,available=available))
    if path.startswith('/product/'):
        pid=path.split('/')[-1]
        with transaction() as db: p=db.one('SELECT p.*,b.name AS branch FROM products p JOIN branches b ON b.id=p.branch_id WHERE p.id=? AND p.active=1 AND b.active=1',pid)
        require(p,'Product not found.',404)
        return reply(req,start,render(req,'product.html',product=p))
    if path in ('/login','/register','/verify'):
        if req.user: return redirect(req,start,'/')
        return reply(req,start,auth_page(req,path[1:],q.get('email','')[:254]))
    if path=='/cart':
        user=req.customer()
        with transaction() as db: rows=cart_items(db,user)
        return reply(req,start,render(req,'cart.html',rows=rows,total=sum(r['qty']*r['price'] for r in rows),quote=cart_quote(rows),request_id=new_id()))
    if path=='/orders':
        user=req.customer()
        with transaction() as db:
            orders=db.all('SELECT * FROM orders WHERE user_id=? ORDER BY created DESC,id DESC',user)
            items={}
            for row in db.all('SELECT i.* FROM order_items i JOIN orders o ON o.id=i.order_id WHERE o.user_id=? ORDER BY i.name',user): items.setdefault(row['order_id'],[]).append(row)
        return reply(req,start,render(req,'orders.html',orders=orders,items=items))
    if path=='/admin':
        req.admin(); tab=q.get('tab','overview')
        if tab not in ('overview','inventory','branches','orders','activity'): tab='overview'
        return reply(req,start,render(req,'admin.html',**admin_data(tab)))
    if path=='/favicon.ico': return reply(req,start,status=204,ctype='text/plain')
    raise BusinessError('The requested page does not exist.',404)

def post(req,start):
    req.load_form(); f=req.form; path=req.path
    email=email_normalize(f.get('email',''))
    if path in ('/register','/verify','/resend','/login'):
        require(not req.user,'Sign out before switching accounts.')
        if path=='/register':
            with transaction(True) as db: code=register(db,email,f.get('password',''))
            return reply(req,start,auth_page(req,'verify',email,demo_code=code))
        if path=='/resend':
            with transaction(True) as db: code=resend(db,email)
            return reply(req,start,auth_page(req,'verify',email,demo_code=code))
        if path=='/verify':
            with transaction(True) as db:
                user=verify(db,email,f.get('code',''))
                if user: req.authenticate(db,user['id'])
            if not user: return reply(req,start,auth_page(req,'verify',email,'Invalid or expired verification code. Request another if necessary.'),400)
            return redirect(req,start,'/','Account verified. Welcome to Hashmi Mart!')
        if path=='/login':
            with transaction(True) as db:
                user,error=login(db,email,f.get('password',''),req.env.get('REMOTE_ADDR','unknown'))
                if user and user['verified']: req.authenticate(db,user['id'])
            if error: return reply(req,start,auth_page(req,'login',email,error),429 if error.startswith('Too many') else 400)
            if not user['verified']: return reply(req,start,auth_page(req,'verify',email,'Verify your email before signing in.'),400)
            return redirect(req,start,'/admin' if user['role']=='admin' else '/')
    if path=='/logout':
        with transaction(True) as db: req.authenticate(db)
        return redirect(req,start,'/')
    if path in ('/cart/add','/cart/update'):
        user=req.customer(); qty=whole(f.get('qty','1'),1 if path.endswith('add') else 0,99,'Quantity')
        with transaction(True) as db: update_cart(db,user,f.get('id',''),qty,path.endswith('add'))
        return redirect(req,start,'/cart','Cart updated.')
    if path=='/checkout':
        user=req.customer()
        with transaction(True) as db:
            order=checkout(db,user,f.get('request_id',''),f.get('quote',''),f.get('address','').strip(),f.get('phone','').strip(),f.get('method',''),f.get('demo_result','success'))
        if order['method']=='card_hosted' and order['status']=='awaiting_payment':
            return redirect(req,start,create_hosted_session(order['id'],user))
        return redirect(req,start,'/orders','Order placed successfully.')
    if path=='/payment/retry':
        user=req.customer(); return redirect(req,start,create_hosted_session(f.get('id',''),user))
    if path.startswith('/admin/'):
        actor=req.admin(); pid=f.get('id',''); tab='inventory'
        with transaction(True) as db:
            if path=='/admin/product': save_product(db,actor,f)
            elif path=='/admin/product/toggle': toggle_product(db,actor,pid)
            elif path=='/admin/branch': save_branch(db,actor,f); tab='branches'
            elif path=='/admin/branch/toggle': toggle_branch(db,actor,pid); tab='branches'
            elif path=='/admin/order': change_order(db,actor,pid,f.get('status','')); tab='orders'
            else: raise BusinessError('Unknown operation.',404)
        return redirect(req,start,'/admin?tab='+tab,'Changes saved.')
    raise BusinessError('Unknown operation.',404)

def application(environ,start_response):
    req=None
    try:
        req=Request(environ)
        if req.path=='/static/style.css' and req.method=='GET':
            return reply(req,start_response,(ROOT/'static'/'style.css').read_bytes(),ctype='text/css; charset=utf-8')
        if req.path=='/health' and req.method=='GET':
            try:
                with transaction() as db: db.one('SELECT COUNT(*) AS n FROM branches')
                return reply(req,start_response,'{"status":"ok"}',ctype='application/json')
            except Exception:
                return reply(req,start_response,'{"status":"error"}',503,ctype='application/json')
        if req.path=='/webhooks/stripe' and req.method=='POST':
            payload=req.body(1024*1024); event=verified_event(payload,environ.get('HTTP_STRIPE_SIGNATURE',''))
            with transaction(True) as db: process_event(db,event)
            return reply(req,start_response,'{"received":true}',ctype='application/json')
        req.load_session()
        if req.method=='GET': return get(req,start_response)
        if req.method=='POST': return post(req,start_response)
        raise BusinessError('Method not allowed.',405)
    except BusinessError as exc:
        if req and req.path=='/webhooks/stripe': return reply(req,start_response,json.dumps({'error':str(exc)}),exc.status,ctype='application/json')
        if req and req.path in ('/login','/register','/verify','/resend'):
            mode='verify' if req.path=='/resend' else req.path[1:]
            return reply(req,start_response,auth_page(req,mode,email_normalize(req.form.get('email','')),str(exc)),exc.status)
        if req: return reply(req,start_response,render(req,'error.html',error=str(exc),status=exc.status),exc.status)
        return reply(req,start_response,'Invalid request.',400,ctype='text/plain')
    except Exception:
        traceback.print_exc(file=sys.stderr)
        if req and req.path=='/webhooks/stripe': return reply(req,start_response,'{"error":"Temporary server error"}',500,ctype='application/json')
        if req: return reply(req,start_response,render(req,'error.html',error='A temporary server error occurred. Please check your cart or orders before trying again.',status=500),500)
        return reply(req,start_response,'Server error',500,ctype='text/plain')

if __name__=='__main__':
    if not os.getenv('RENDER') and demo_mode():
        os.environ.setdefault('ADMIN_EMAIL','admin@hashmimart.test')
        os.environ.setdefault('ADMIN_PASSWORD','HashmiLocal!2026')
    initialize()
    if '--init' not in sys.argv:
        port=int(os.getenv('PORT','8000'))
        print(f'Hashmi Mart: http://localhost:{port}')
        if demo_mode(): print('DEMO MODE: email codes are displayed on screen; simulated card payments are not real transactions.')
        with make_server(os.getenv('HOST','127.0.0.1'),port,application) as server: server.serve_forever()
