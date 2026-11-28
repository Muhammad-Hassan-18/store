"""Authentication, email verification, session lifecycle, and rate limits."""
import os, time, re, secrets, smtplib, ssl, hmac
from email.message import EmailMessage
from db import new_id, now, token_hash, password_hash, password_matches
from commerce import BusinessError, require, demo_mode

SESSION_SECONDS=7*86400

def email_normalize(value): return (value or '').strip().lower()
def valid_email(value): return len(value)<=254 and bool(re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',value))

def issue_otp(db,email):
    # Serialize OTP requests for one account, including first request.
    db.execute('UPDATE users SET verified=verified WHERE email=?',email)
    current=db.one('SELECT * FROM otp WHERE email=?',email)
    timestamp=int(time.time())
    require(not current or timestamp-current['sent']>=60,'Please wait 60 seconds before requesting another verification code.',429)
    code=f'{secrets.randbelow(1000000):06d}'
    db.execute('''INSERT INTO otp(email,code_hash,expires,sent,attempts) VALUES(?,?,?,?,0)
                  ON CONFLICT(email) DO UPDATE SET code_hash=excluded.code_hash,expires=excluded.expires,sent=excluded.sent,attempts=0''',email,password_hash(code),timestamp+600,timestamp)
    if os.getenv('SMTP_HOST'):
        message=EmailMessage(); message['From']=os.environ['SMTP_FROM']; message['To']=email
        message['Subject']='Verify your Hashmi Mart account'
        message.set_content(f'Your Hashmi Mart verification code is {code}. It expires in 10 minutes. If you did not request it, ignore this message.')
        try:
            with smtplib.SMTP(os.environ['SMTP_HOST'],int(os.getenv('SMTP_PORT','587')),timeout=10) as smtp:
                smtp.starttls(context=ssl.create_default_context())
                if os.getenv('SMTP_USER'): smtp.login(os.environ['SMTP_USER'],os.environ['SMTP_PASSWORD'])
                smtp.send_message(message)
        except (OSError,smtplib.SMTPException) as exc:
            raise BusinessError('Email delivery failed. Please try again later.',503) from exc
        return None
    require(demo_mode(),'Email delivery is not configured.',503)
    return code

def register(db,email,password):
    require(valid_email(email),'Enter a valid email address.')
    require(8<=len(password)<=128,'Password must contain 8–128 characters.')
    existing=db.one('SELECT id FROM users WHERE email=?',email)
    require(existing is None,'An account already exists. Sign in or verify your account.')
    require(db.execute('INSERT INTO users VALUES(?,?,?,?,0,?) ON CONFLICT(email) DO NOTHING',new_id(),email,password_hash(password),'customer',now()).rowcount==1,'An account already exists. Sign in or verify your account.')
    return issue_otp(db,email)

def resend(db,email):
    user=db.one('SELECT * FROM users WHERE email=?',email)
    require(user and not user['verified'],'There is no unverified account for this address.')
    return issue_otp(db,email)

def verify(db,email,code):
    # Returns a result rather than throwing, so invalid attempts commit.
    db.execute('UPDATE users SET verified=verified WHERE email=?',email)
    user=db.one('SELECT * FROM users WHERE email=?',email)
    otp=db.one('SELECT * FROM otp WHERE email=?',email)
    if not user or user['verified'] or not otp or otp['expires']<time.time() or otp['attempts']>=5: return None
    db.execute('UPDATE otp SET attempts=attempts+1 WHERE email=?',email)
    if len(code)!=6 or not code.isdigit() or not password_matches(code,otp['code_hash']): return None
    db.execute('UPDATE users SET verified=1 WHERE id=?',user['id'])
    db.execute('DELETE FROM otp WHERE email=?',email)
    return dict(user)

def login(db,email,password,ip):
    """Rate-limit both account+IP and IP-wide password guesses; commit failures."""
    timestamp=int(time.time()); keys=[token_hash('account:'+email+':'+ip), token_hash('ip:'+ip)]
    for key in sorted(keys):
        db.execute('INSERT INTO login_limits VALUES(?,0,?) ON CONFLICT(key) DO NOTHING',key,timestamp)
        db.execute('UPDATE login_limits SET attempts=attempts WHERE key=?',key)
    for key,limit in zip(keys,(8,30)):
        row=db.one('SELECT * FROM login_limits WHERE key=?',key)
        if timestamp-row['window_start']>=900:
            db.execute('UPDATE login_limits SET attempts=0,window_start=? WHERE key=?',timestamp,key)
        elif row['attempts']>=limit: return None,'Too many attempts. Try again in 15 minutes.'
    user=db.one('SELECT * FROM users WHERE email=?',email)
    # A dummy hash reduces the timing difference for nonexistent accounts.
    stored=user['password'] if user else '00000000000000000000000000000000:'+'0'*64
    correct=len(password)<=128 and password_matches(password,stored)
    if not user or not correct:
        for key in keys: db.execute('UPDATE login_limits SET attempts=attempts+1 WHERE key=?',key)
        return None,'Incorrect email or password.'
    db.execute('DELETE FROM login_limits WHERE key=?',keys[0])
    return dict(user),None

def create_session(db,user_id=None):
    token=secrets.token_urlsafe(32); csrf=secrets.token_urlsafe(32)
    db.execute('INSERT INTO sessions VALUES(?,?,?,?)',token_hash(token),user_id,csrf,int(time.time())+SESSION_SECONDS)
    return token,csrf

def get_session(db,token):
    row=db.one('SELECT * FROM sessions WHERE token=? AND expires>?',token_hash(token),int(time.time())) if token else None
    if row: return token,row['csrf'],row['user_id'],False
    token,csrf=create_session(db); return token,csrf,None,True

def rotate_session(db,old_token,user_id=None):
    if old_token: db.execute('DELETE FROM sessions WHERE token=?',token_hash(old_token))
    return create_session(db,user_id)

def session_cookie(token):
    secure='; Secure' if os.getenv('RENDER') or os.getenv('SECURE_COOKIE')=='1' else ''
    return f'hm_session={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_SECONDS}{secure}'
