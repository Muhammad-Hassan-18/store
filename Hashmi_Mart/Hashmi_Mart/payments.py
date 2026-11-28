"""Optional hosted Stripe Checkout. Card data never enters Hashmi Mart.

Without configured credentials this integration stays disabled, and demo card
payments are explicitly simulated. Real payment status is set only by a signed
webhook, never a browser redirect.
"""
import os, json, time, hmac, hashlib
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from db import transaction, now
from commerce import require, BusinessError, card_enabled, restock, audit

def _stripe_api(path,fields,key):
    request=Request('https://api.stripe.com/v1/'+path, data=urlencode(fields).encode(),method='POST',headers={
        'Authorization':'Bearer '+os.environ['STRIPE_SECRET_KEY'],
        'Content-Type':'application/x-www-form-urlencoded', 'Idempotency-Key':key,
    })
    try:
        with urlopen(request,timeout=12) as r: return json.load(r)
    except (HTTPError,URLError,TimeoutError) as exc:
        raise BusinessError('Hosted payment could not be started. Your pending order is saved; retry from My orders.',503) from exc

def create_hosted_session(order_id,user_id):
    require(card_enabled(),'Hosted card payment is not configured.',503)
    with transaction() as db:
        order=db.one('SELECT * FROM orders WHERE id=? AND user_id=?',order_id,user_id)
        require(order and order['status']=='awaiting_payment' and order['payment']=='pending','No pending payment for this order.',409)
        old=db.one('SELECT * FROM gateway_sessions WHERE order_id=?',order_id)
        if old: return old['url']
        total=order['total']
    base=os.environ['PUBLIC_BASE_URL'].rstrip('/')
    require(urlsplit(base).scheme=='https','Payment requires an HTTPS public base URL.',503)
    # PKR has 2 decimal minor units. Prices in this app are whole PKR.
    fields={'mode':'payment','payment_method_types[0]':'card',
        'client_reference_id':order_id,'metadata[order_id]':order_id,
        'line_items[0][price_data][currency]':'pkr',
        'line_items[0][price_data][unit_amount]':str(total*100),
        'line_items[0][price_data][product_data][name]':'Hashmi Mart order '+order_id[:8],
        'line_items[0][quantity]':'1',
        'success_url':base+'/orders?notice=Payment+confirmation+is+being+processed.',
        'cancel_url':base+'/orders?notice=Payment+not+completed.+You+can+retry.'}
    result=_stripe_api('checkout/sessions',fields,'hashmi-order-'+order_id)
    url=result.get('url',''); sid=result.get('id','')
    require(urlsplit(url).scheme=='https' and urlsplit(url).hostname=='checkout.stripe.com' and sid.startswith('cs_'),'Unexpected payment provider response.',503)
    with transaction(True) as db:
        db.execute('INSERT INTO gateway_sessions VALUES(?,?,?) ON CONFLICT(order_id) DO NOTHING',order_id,sid,url)
    return url

def verified_event(payload,signature):
    secret=os.getenv('STRIPE_WEBHOOK_SECRET','')
    require(bool(secret),'Webhook disabled.',503)
    parts={}
    for item in signature.split(','):
        k,sep,v=item.partition('=')
        if sep: parts.setdefault(k,[]).append(v)
    try: timestamp=int(parts['t'][0])
    except (KeyError,ValueError,IndexError): raise BusinessError('Invalid webhook signature.')
    require(abs(time.time()-timestamp)<=300,'Webhook timestamp outside tolerance.')
    expected=hmac.new(secret.encode(),str(timestamp).encode()+b'.'+payload,hashlib.sha256).hexdigest()
    require(any(hmac.compare_digest(expected,v) for v in parts.get('v1',[])),'Invalid webhook signature.')
    try: event=json.loads(payload)
    except ValueError: raise BusinessError('Invalid webhook payload.')
    require(isinstance(event,dict) and event.get('id'),'Invalid webhook event.')
    return event

def process_event(db,event):
    event_type=event.get('type','')
    if event_type not in ('checkout.session.completed','checkout.session.async_payment_succeeded','checkout.session.expired'): return
    obj=event.get('data',{}).get('object',{})
    oid=obj.get('metadata',{}).get('order_id',''); sid=obj.get('id','')
    if not oid or not sid: return
    db.execute('UPDATE orders SET status=status WHERE id=?',oid)
    order=db.one('SELECT * FROM orders WHERE id=?',oid)
    if not order or order['method']!='card_hosted': return
    stored=db.one('SELECT * FROM gateway_sessions WHERE order_id=?',oid)
    if stored: require(stored['session_id']==sid,'Payment session does not match.')
    if db.one('SELECT event_id FROM webhook_events WHERE event_id=?',event['id']): return
    require(obj.get('client_reference_id')==oid and obj.get('currency')=='pkr' and obj.get('amount_total')==order['total']*100,'Payment amount, currency or reference mismatch.')
    db.execute('INSERT INTO webhook_events VALUES(?,?)',event['id'],now())
    if order['payment']!='pending' or order['status']!='awaiting_payment': return
    if event_type=='checkout.session.expired':
        require(obj.get('payment_status')!='paid','Unexpected paid expiry event.')
        restock(db,oid)
        db.execute("UPDATE orders SET status='cancelled',payment='void' WHERE id=?",oid)
        audit(db,'gateway','payment_expired',oid)
    elif obj.get('payment_status')=='paid':
        db.execute("UPDATE orders SET status='placed',payment='paid',paid_at=? WHERE id=?",now(),oid)
        audit(db,'gateway','payment_confirmed',oid)
