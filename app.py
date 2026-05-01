from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, timedelta
from functools import wraps
import os

app = Flask(__name__)
app.secret_key = 'buyme-secret-key-change-in-prod'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///buyme.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)

# ─────────────────────────────────────────
# MODELS
# ─────────────────────────────────────────

class User(db.Model):
    __tablename__ = 'users'
    user_id    = db.Column(db.Integer, primary_key=True)
    username   = db.Column(db.String(80), unique=True, nullable=False)
    email      = db.Column(db.String(120), unique=True, nullable=False)
    password   = db.Column(db.String(256), nullable=False)
    role       = db.Column(db.Enum('buyer_seller', 'customer_rep', 'admin'), default='buyer_seller')
    is_active  = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('users.user_id'), nullable=True)

    is_anonymous = db.Column(db.Boolean, default=False)  # hide username in bid history

    items      = db.relationship('Item', backref='seller', foreign_keys='Item.seller_id', lazy=True)
    bids       = db.relationship('Bid', backref='bidder', lazy=True)
    alerts     = db.relationship('Alert', backref='user', lazy=True)


class Category(db.Model):
    __tablename__ = 'categories'
    category_id = db.Column(db.Integer, primary_key=True)
    parent_id   = db.Column(db.Integer, db.ForeignKey('categories.category_id'), nullable=True)
    name        = db.Column(db.String(100), nullable=False)
    description = db.Column(db.String(255))
    attributes  = db.Column(db.JSON)   # list of required attr names for this category

    children    = db.relationship('Category', backref=db.backref('parent', remote_side='Category.category_id'), lazy=True)
    items       = db.relationship('Item', backref='category', lazy=True)


class Item(db.Model):
    __tablename__ = 'items'
    item_id       = db.Column(db.Integer, primary_key=True)
    seller_id     = db.Column(db.Integer, db.ForeignKey('users.user_id'), nullable=False)
    category_id   = db.Column(db.Integer, db.ForeignKey('categories.category_id'), nullable=False)
    title         = db.Column(db.String(200), nullable=False)
    description   = db.Column(db.Text)
    start_price   = db.Column(db.Numeric(10, 2), nullable=False)
    min_price     = db.Column(db.Numeric(10, 2), nullable=False)   # secret reserve
    bid_increment = db.Column(db.Numeric(10, 2), nullable=False)
    current_price = db.Column(db.Numeric(10, 2))
    start_time    = db.Column(db.DateTime, default=datetime.utcnow)
    end_time      = db.Column(db.DateTime, nullable=False)
    status        = db.Column(db.Enum('active', 'closed', 'cancelled'), default='active')
    created_at    = db.Column(db.DateTime, default=datetime.utcnow)
    image_url     = db.Column(db.String(500), nullable=True)

    bids          = db.relationship('Bid', backref='item', lazy=True, order_by='Bid.amount.desc()')
    attributes    = db.relationship('ItemAttribute', backref='item', lazy=True, cascade='all, delete-orphan')
    result        = db.relationship('AuctionResult', backref='item', uselist=False, lazy=True)

    @property
    def top_bid(self):
        return self.bids[0] if self.bids else None

    @property
    def display_price(self):
        return self.current_price if self.current_price else self.start_price


class ItemAttribute(db.Model):
    __tablename__ = 'item_attributes'
    attr_id   = db.Column(db.Integer, primary_key=True)
    item_id   = db.Column(db.Integer, db.ForeignKey('items.item_id'), nullable=False)
    attr_name = db.Column(db.String(100), nullable=False)
    attr_value = db.Column(db.String(255))


class Bid(db.Model):
    __tablename__ = 'bids'
    bid_id         = db.Column(db.Integer, primary_key=True)
    item_id        = db.Column(db.Integer, db.ForeignKey('items.item_id'), nullable=False)
    bidder_id      = db.Column(db.Integer, db.ForeignKey('users.user_id'), nullable=False)
    amount         = db.Column(db.Numeric(10, 2), nullable=False)
    auto_bid_limit = db.Column(db.Numeric(10, 2), nullable=True)   # secret
    placed_at      = db.Column(db.DateTime, default=datetime.utcnow)
    is_auto        = db.Column(db.Boolean, default=False)


class Alert(db.Model):
    __tablename__ = 'alerts'
    alert_id    = db.Column(db.Integer, primary_key=True)
    user_id     = db.Column(db.Integer, db.ForeignKey('users.user_id'), nullable=False)
    keywords    = db.Column(db.String(255))
    category_id = db.Column(db.Integer, db.ForeignKey('categories.category_id'), nullable=True)
    attr_filters = db.Column(db.JSON)
    created_at  = db.Column(db.DateTime, default=datetime.utcnow)


class AuctionResult(db.Model):
    __tablename__ = 'auction_results'
    result_id   = db.Column(db.Integer, primary_key=True)
    item_id     = db.Column(db.Integer, db.ForeignKey('items.item_id'), nullable=False)
    winner_id   = db.Column(db.Integer, db.ForeignKey('users.user_id'), nullable=True)
    final_price = db.Column(db.Numeric(10, 2))
    closed_at   = db.Column(db.DateTime, default=datetime.utcnow)

    winner = db.relationship('User', backref='wins')


class OutbidNotification(db.Model):
    __tablename__ = 'outbid_notifications'
    notif_id   = db.Column(db.Integer, primary_key=True)
    user_id    = db.Column(db.Integer, db.ForeignKey('users.user_id'), nullable=False)
    item_id    = db.Column(db.Integer, db.ForeignKey('items.item_id'), nullable=False)
    message    = db.Column(db.String(300))
    is_read    = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', backref='notifications')
    item = db.relationship('Item', backref='notifications')


# ─────────────────────────────────────────
# AUTH DECORATORS
# ─────────────────────────────────────────

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please log in first.', 'warning')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated

def role_required(*roles):
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if session.get('role') not in roles:
                flash('Access denied.', 'danger')
                return redirect(url_for('index'))
            return f(*args, **kwargs)
        return decorated
    return decorator


# ─────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────

def close_expired_auctions():
    """Close any active auctions whose end_time has passed."""
    now = datetime.utcnow()
    expired = Item.query.filter(Item.status == 'active', Item.end_time <= now).all()
    for item in expired:
        item.status = 'closed'
        top = item.top_bid
        result = AuctionResult(
            item_id=item.item_id,
            winner_id=top.bidder_id if top and float(top.amount) >= float(item.min_price) else None,
            final_price=top.amount if top else None,
            closed_at=now
        )
        db.session.add(result)
    if expired:
        db.session.commit()


def process_auto_bids(item, new_bid):
    """After a manual bid, trigger auto-bids from other bidders."""
    auto_bidders = (
        Bid.query
        .filter(Bid.item_id == item.item_id,
                Bid.auto_bid_limit != None,
                Bid.bidder_id != new_bid.bidder_id)
        .order_by(Bid.auto_bid_limit.desc())
        .all()
    )
    for ab in auto_bidders:
        next_amount = float(item.current_price) + float(item.bid_increment)
        if float(ab.auto_bid_limit) >= next_amount:
            auto = Bid(
                item_id=item.item_id,
                bidder_id=ab.bidder_id,
                amount=next_amount,
                is_auto=True
            )
            item.current_price = next_amount
            db.session.add(auto)
            db.session.commit()
            break
        else:
            # Auto-bid limit exceeded — notify this bidder
            msg = (f"You've been outbid on \"{item.title}\"! "
                   f"Current price ${float(item.current_price):.2f} exceeds your "
                   f"auto-bid limit of ${float(ab.auto_bid_limit):.2f}.")
            notif = OutbidNotification(
                user_id=ab.bidder_id,
                item_id=item.item_id,
                message=msg
            )
            db.session.add(notif)
    db.session.commit()

    # Also notify the manual bidder's previous leading bid if they set no auto limit
    prev_leaders = (
        Bid.query
        .filter(Bid.item_id == item.item_id,
                Bid.bidder_id != new_bid.bidder_id,
                Bid.auto_bid_limit == None)
        .order_by(Bid.placed_at.desc())
        .all()
    )
    seen = set()
    for pb in prev_leaders:
        if pb.bidder_id not in seen:
            seen.add(pb.bidder_id)
            msg = (f"You've been outbid on \"{item.title}\"! "
                   f"New price: ${float(new_bid.amount):.2f}.")
            notif = OutbidNotification(
                user_id=pb.bidder_id,
                item_id=item.item_id,
                message=msg
            )
            db.session.add(notif)
    db.session.commit()


def fire_alerts(item):
    """Store alert notifications for users whose alerts match a newly listed item."""
    alerts = Alert.query.all()
    for alert in alerts:
        if alert.user_id == item.seller_id:
            continue  # Don't notify seller about their own listing
        keyword_match = True
        if alert.keywords:
            words = [w.strip().lower() for w in alert.keywords.split(',') if w.strip()]
            text = (item.title + ' ' + (item.description or '')).lower()
            keyword_match = any(w in text for w in words)
        cat_match = True
        if alert.category_id:
            cat_ids = get_descendant_ids(alert.category_id)
            cat_match = item.category_id in cat_ids
        if keyword_match and cat_match:
            # Store as a lightweight notification in the Alert's attr_filters field
            notifs = alert.attr_filters or {}
            hits = notifs.get('hits', [])
            hits.append({'item_id': item.item_id, 'title': item.title,
                         'notified_at': datetime.utcnow().isoformat()})
            alert.attr_filters = {**notifs, 'hits': hits[-20:]}  # keep last 20
    db.session.commit()


# ─────────────────────────────────────────
# PUBLIC ROUTES
# ─────────────────────────────────────────

@app.route('/')
def index():
    close_expired_auctions()
    items = Item.query.filter_by(status='active').order_by(Item.end_time.asc()).limit(12).all()
    categories = Category.query.filter_by(parent_id=None).all()
    return render_template('index.html', items=items, categories=categories)


@app.route('/search')
def search():
    close_expired_auctions()
    q          = request.args.get('q', '')
    cat_id     = request.args.get('category', type=int)
    min_price  = request.args.get('min_price', type=float)
    max_price  = request.args.get('max_price', type=float)
    sort       = request.args.get('sort', 'end_asc')

    query = Item.query.filter_by(status='active')

    if q:
        query = query.filter(Item.title.ilike(f'%{q}%') | Item.description.ilike(f'%{q}%'))
    if cat_id:
        # include subcategories
        cat_ids = get_descendant_ids(cat_id)
        query = query.filter(Item.category_id.in_(cat_ids))
    if min_price is not None:
        query = query.filter(Item.current_price >= min_price)
    if max_price is not None:
        query = query.filter(Item.current_price <= max_price)

    if sort == 'end_asc':
        query = query.order_by(Item.end_time.asc())
    elif sort == 'price_asc':
        query = query.order_by(Item.current_price.asc())
    elif sort == 'price_desc':
        query = query.order_by(Item.current_price.desc())
    elif sort == 'newest':
        query = query.order_by(Item.created_at.desc())

    items = query.all()
    categories = Category.query.filter_by(parent_id=None).all()
    return render_template('search.html', items=items, categories=categories,
                           q=q, cat_id=cat_id, sort=sort)


def get_descendant_ids(category_id):
    ids = [category_id]
    children = Category.query.filter_by(parent_id=category_id).all()
    for c in children:
        ids.extend(get_descendant_ids(c.category_id))
    return ids


@app.route('/item/<int:item_id>')
def item_detail(item_id):
    close_expired_auctions()
    item = Item.query.get_or_404(item_id)
    bids = Bid.query.filter_by(item_id=item_id).order_by(Bid.placed_at.desc()).all()

    # Similar items: same category, active, within preceding month, not this item
    one_month_ago = datetime.utcnow() - timedelta(days=30)
    similar = (Item.query
               .filter(Item.category_id == item.category_id,
                       Item.status == 'active',
                       Item.item_id != item_id,
                       Item.created_at >= one_month_ago)
               .limit(4).all())

    return render_template('item_detail.html', item=item, bids=bids, similar=similar)


# ─────────────────────────────────────────
# AUTH ROUTES
# ─────────────────────────────────────────

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form['username'].strip()
        email    = request.form['email'].strip()
        password = request.form['password']

        if User.query.filter_by(username=username).first():
            flash('Username already taken.', 'danger')
            return redirect(url_for('register'))
        if User.query.filter_by(email=email).first():
            flash('Email already registered.', 'danger')
            return redirect(url_for('register'))

        user = User(username=username, email=email,
                    password=generate_password_hash(password))
        db.session.add(user)
        db.session.commit()
        flash('Account created! Please log in.', 'success')
        return redirect(url_for('login'))
    return render_template('register.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username'].strip()
        password = request.form['password']
        user = User.query.filter_by(username=username).first()

        if user and user.is_active and check_password_hash(user.password, password):
            session['user_id']  = user.user_id
            session['username'] = user.username
            session['role']     = user.role
            flash(f'Welcome back, {user.username}!', 'success')
            return redirect(url_for('index'))
        flash('Invalid credentials.', 'danger')
    return render_template('login.html')


@app.route('/logout')
def logout():
    session.clear()
    flash('Logged out.', 'info')
    return redirect(url_for('index'))


@app.route('/profile')
@login_required
def profile():
    user = User.query.get(session['user_id'])
    my_items = Item.query.filter_by(seller_id=user.user_id).order_by(Item.created_at.desc()).all()
    my_bids  = Bid.query.filter_by(bidder_id=user.user_id).order_by(Bid.placed_at.desc()).all()
    my_alerts = Alert.query.filter_by(user_id=user.user_id).all()
    my_notifications = OutbidNotification.query.filter_by(user_id=user.user_id).order_by(
        OutbidNotification.created_at.desc()).limit(20).all()
    return render_template('profile.html', user=user, my_items=my_items,
                           my_bids=my_bids, my_alerts=my_alerts,
                           my_notifications=my_notifications)


@app.route('/toggle_anonymous', methods=['POST'])
@login_required
def toggle_anonymous():
    user = User.query.get(session['user_id'])
    user.is_anonymous = not user.is_anonymous
    db.session.commit()
    state = "enabled" if user.is_anonymous else "disabled"
    flash(f'Anonymous bidding {state}.', 'info')
    return redirect(url_for('profile'))


@app.route('/notifications/mark_read', methods=['POST'])
@login_required
def mark_notifications_read():
    OutbidNotification.query.filter_by(user_id=session['user_id'], is_read=False).update({'is_read': True})
    db.session.commit()
    return redirect(url_for('profile'))



@login_required
def delete_account():
    user = User.query.get(session['user_id'])
    user.is_active = False
    db.session.commit()
    session.clear()
    flash('Account deactivated.', 'info')
    return redirect(url_for('index'))


# ─────────────────────────────────────────
# SELLER ROUTES
# ─────────────────────────────────────────

@app.route('/item/new', methods=['GET', 'POST'])
@login_required
def new_item():
    categories = Category.query.all()
    if request.method == 'POST':
        cat_id = int(request.form['category_id'])
        category = Category.query.get(cat_id)

        duration_hours = int(request.form.get('duration_hours', 24))
        end_time = datetime.utcnow() + timedelta(hours=duration_hours)

        start_price   = float(request.form['start_price'])
        item = Item(
            seller_id     = session['user_id'],
            category_id   = cat_id,
            title         = request.form['title'].strip(),
            description   = request.form['description'].strip(),
            start_price   = start_price,
            min_price     = float(request.form['min_price']),
            bid_increment = float(request.form['bid_increment']),
            current_price = start_price,
            end_time      = end_time,
            image_url     = request.form.get('image_url', '').strip() or None,
        )
        db.session.add(item)
        db.session.flush()

        # Save category-specific attributes
        if category.attributes:
            for attr_name in category.attributes:
                val = request.form.get(f'attr_{attr_name}', '').strip()
                if val:
                    db.session.add(ItemAttribute(item_id=item.item_id,
                                                  attr_name=attr_name,
                                                  attr_value=val))
        db.session.commit()

        # Fire matching alerts
        fire_alerts(item)

        flash('Auction listed!', 'success')
        return redirect(url_for('item_detail', item_id=item.item_id))

    return render_template('new_item.html', categories=categories)


@app.route('/item/<int:item_id>/cancel', methods=['POST'])
@login_required
def cancel_item(item_id):
    item = Item.query.get_or_404(item_id)
    if item.seller_id != session['user_id'] and session['role'] not in ('admin', 'customer_rep'):
        flash('Not authorized.', 'danger')
        return redirect(url_for('item_detail', item_id=item_id))
    item.status = 'cancelled'
    db.session.commit()
    flash('Auction cancelled.', 'info')
    return redirect(url_for('profile'))


# ─────────────────────────────────────────
# BIDDING ROUTES
# ─────────────────────────────────────────

@app.route('/item/<int:item_id>/bid', methods=['POST'])
@login_required
def place_bid(item_id):
    item = Item.query.get_or_404(item_id)

    if item.status != 'active':
        flash('This auction is no longer active.', 'danger')
        return redirect(url_for('item_detail', item_id=item_id))
    if item.seller_id == session['user_id']:
        flash('You cannot bid on your own item.', 'danger')
        return redirect(url_for('item_detail', item_id=item_id))

    bid_amount     = float(request.form['bid_amount'])
    auto_bid_limit = request.form.get('auto_bid_limit')
    auto_bid_limit = float(auto_bid_limit) if auto_bid_limit else None

    min_valid = float(item.current_price) + float(item.bid_increment)
    if bid_amount < min_valid:
        flash(f'Bid must be at least ${min_valid:.2f}.', 'danger')
        return redirect(url_for('item_detail', item_id=item_id))

    bid = Bid(
        item_id        = item_id,
        bidder_id      = session['user_id'],
        amount         = bid_amount,
        auto_bid_limit = auto_bid_limit,
    )
    item.current_price = bid_amount
    db.session.add(bid)
    db.session.commit()

    process_auto_bids(item, bid)

    flash('Bid placed!', 'success')
    return redirect(url_for('item_detail', item_id=item_id))


# ─────────────────────────────────────────
# ALERTS
# ─────────────────────────────────────────

@app.route('/alerts/new', methods=['POST'])
@login_required
def new_alert():
    alert = Alert(
        user_id     = session['user_id'],
        keywords    = request.form.get('keywords', '').strip(),
        category_id = request.form.get('category_id') or None,
    )
    db.session.add(alert)
    db.session.commit()
    flash('Alert saved!', 'success')
    return redirect(url_for('profile'))


@app.route('/alerts/<int:alert_id>/delete', methods=['POST'])
@login_required
def delete_alert(alert_id):
    alert = Alert.query.get_or_404(alert_id)
    if alert.user_id != session['user_id']:
        flash('Not authorized.', 'danger')
        return redirect(url_for('profile'))
    db.session.delete(alert)
    db.session.commit()
    flash('Alert removed.', 'info')
    return redirect(url_for('profile'))


# ─────────────────────────────────────────
# CUSTOMER REP ROUTES
# ─────────────────────────────────────────

@app.route('/rep/dashboard')
@login_required
@role_required('customer_rep', 'admin')
def rep_dashboard():
    users = User.query.filter_by(role='buyer_seller').order_by(User.created_at.desc()).all()
    flagged_items = Item.query.filter_by(status='active').order_by(Item.created_at.desc()).all()
    return render_template('rep_dashboard.html', users=users, flagged_items=flagged_items)


@app.route('/rep/user/<int:user_id>/edit', methods=['GET', 'POST'])
@login_required
@role_required('customer_rep', 'admin')
def rep_edit_user(user_id):
    user = User.query.get_or_404(user_id)
    if request.method == 'POST':
        user.username = request.form['username'].strip()
        user.email    = request.form['email'].strip()
        if request.form.get('new_password'):
            user.password = generate_password_hash(request.form['new_password'])
        db.session.commit()
        flash('User updated.', 'success')
        return redirect(url_for('rep_dashboard'))
    return render_template('rep_edit_user.html', user=user)


@app.route('/rep/bid/<int:bid_id>/remove', methods=['POST'])
@login_required
@role_required('customer_rep', 'admin')
def rep_remove_bid(bid_id):
    bid = Bid.query.get_or_404(bid_id)
    item = bid.item
    db.session.delete(bid)
    # Recalculate current price
    top = Bid.query.filter_by(item_id=item.item_id).order_by(Bid.amount.desc()).first()
    item.current_price = top.amount if top else item.start_price
    db.session.commit()
    flash('Bid removed.', 'info')
    return redirect(url_for('item_detail', item_id=item.item_id))


@app.route('/rep/item/<int:item_id>/remove', methods=['POST'])
@login_required
@role_required('customer_rep', 'admin')
def rep_remove_item(item_id):
    item = Item.query.get_or_404(item_id)
    item.status = 'cancelled'
    db.session.commit()
    flash('Auction removed.', 'info')
    return redirect(url_for('rep_dashboard'))


# ─────────────────────────────────────────
# ADMIN ROUTES
# ─────────────────────────────────────────

@app.route('/admin/dashboard')
@login_required
@role_required('admin')
def admin_dashboard():
    from sqlalchemy import func

    total_earnings = db.session.query(func.sum(AuctionResult.final_price)).scalar() or 0

    # Earnings per item
    earnings_per_item = (
        db.session.query(Item.title, AuctionResult.final_price, AuctionResult.closed_at)
        .join(AuctionResult, AuctionResult.item_id == Item.item_id)
        .order_by(AuctionResult.closed_at.desc())
        .limit(20).all()
    )

    # Earnings per category
    earnings_by_cat = (
        db.session.query(Category.name, func.sum(AuctionResult.final_price))
        .join(Item, Item.item_id == AuctionResult.item_id)
        .join(Category, Category.category_id == Item.category_id)
        .group_by(Category.name)
        .all()
    )

    # Best selling users (by total earnings as seller)
    best_sellers = (
        db.session.query(User.username, func.sum(AuctionResult.final_price).label('total'))
        .join(Item, Item.seller_id == User.user_id)
        .join(AuctionResult, AuctionResult.item_id == Item.item_id)
        .group_by(User.username)
        .order_by(db.text('total DESC'))
        .limit(10).all()
    )

    # Best items
    best_items = (
        db.session.query(Item.title, AuctionResult.final_price)
        .join(AuctionResult, AuctionResult.item_id == Item.item_id)
        .order_by(AuctionResult.final_price.desc())
        .limit(10).all()
    )

    reps = User.query.filter_by(role='customer_rep').all()
    return render_template('admin_dashboard.html',
                           total_earnings=total_earnings,
                           earnings_by_cat=earnings_by_cat,
                           best_sellers=best_sellers,
                           best_items=best_items,
                           earnings_per_item=earnings_per_item,
                           reps=reps)


@app.route('/admin/create_rep', methods=['POST'])
@login_required
@role_required('admin')
def admin_create_rep():
    username = request.form['username'].strip()
    email    = request.form['email'].strip()
    password = request.form['password']

    if User.query.filter_by(username=username).first():
        flash('Username already taken.', 'danger')
        return redirect(url_for('admin_dashboard'))

    rep = User(
        username   = username,
        email      = email,
        password   = generate_password_hash(password),
        role       = 'customer_rep',
        created_by = session['user_id']
    )
    db.session.add(rep)
    db.session.commit()
    flash(f'Customer rep {username} created.', 'success')
    return redirect(url_for('admin_dashboard'))


@app.route('/admin/deactivate_rep/<int:user_id>', methods=['POST'])
@login_required
@role_required('admin')
def admin_deactivate_rep(user_id):
    rep = User.query.get_or_404(user_id)
    rep.is_active = False
    db.session.commit()
    flash('Rep deactivated.', 'info')
    return redirect(url_for('admin_dashboard'))


# ─────────────────────────────────────────
# API ENDPOINTS (for JS)
# ─────────────────────────────────────────

@app.route('/api/categories/<int:cat_id>/attributes')
def api_category_attributes(cat_id):
    cat = Category.query.get_or_404(cat_id)
    return jsonify({'attributes': cat.attributes or []})


@app.route('/api/chatbot', methods=['POST'])
def api_chatbot():
    """AI assistant – answers questions about items & the platform."""
    data = request.get_json(force=True)
    user_msg = (data.get('message') or '').strip()
    if not user_msg:
        return jsonify({'reply': 'Please type a message.'})

    # Build context from active listings
    items_ctx = []
    active_items = Item.query.filter_by(status='active').order_by(Item.end_time.asc()).limit(20).all()
    for it in active_items:
        items_ctx.append(
            f"- [{it.item_id}] {it.title} | category: {it.category.name} "
            f"| current price: ${float(it.display_price):.2f} "
            f"| ends: {it.end_time.strftime('%b %d %H:%M UTC')}"
        )
    items_text = '\n'.join(items_ctx) if items_ctx else 'No active listings right now.'

    system_prompt = (
        "You are BuyMe Assistant, a helpful AI for the BuyMe online auction platform. "
        "Help users find items, understand bidding, and navigate the site. "
        "Keep answers concise (2-4 sentences max). "
        "How bidding works: users place bids above the current price by the minimum increment. "
        "Auto-bid: set a max limit and the system bids for you automatically up to that limit. "
        "Auctions close at their listed end time; highest bidder above reserve wins. "
        "Current active listings:\n" + items_text
    )

    api_key = 'AIzaSyCY9JO2G6xj2tY4zXslfii6veB4XNr2-zs'

    import urllib.request, json as _json, urllib.error
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"gemini-2.0-flash:generateContent?key={api_key}")
    payload = _json.dumps({
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"parts": [{"text": user_msg}]}],
        "generationConfig": {"maxOutputTokens": 300, "temperature": 0.7}
    }).encode()
    req = urllib.request.Request(
        url, data=payload,
        headers={'Content-Type': 'application/json'},
        method='POST'
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            result = _json.loads(resp.read())
        reply = result['candidates'][0]['content']['parts'][0]['text']
        return jsonify({'reply': reply})
    except urllib.error.HTTPError as e:
        err_body = e.read().decode()
        return jsonify({'reply': f"Gemini API error {e.code}: {err_body[:200]}"})
    except Exception as e:
        return jsonify({'reply': f"Connection error: {str(e)[:200]}"})


# ─────────────────────────────────────────
# DB INIT + SEED
# ─────────────────────────────────────────

def seed_data():
    # If we already have the new categories (Fashion etc.), nothing to do
    if Category.query.filter_by(name='Fashion').first():
        return

    # If completely empty, seed everything fresh
    fresh = not Category.query.first()

    # ── Top-level categories (add only if missing) ─────────────────
    def get_or_create_cat(name, description, attributes, parent_id=None):
        cat = Category.query.filter_by(name=name, parent_id=parent_id).first()
        if not cat:
            cat = Category(name=name, description=description,
                           attributes=attributes, parent_id=parent_id)
            db.session.add(cat)
            db.session.flush()
        return cat

    electronics  = get_or_create_cat('Electronics', 'All electronic items', [])
    fashion      = get_or_create_cat('Fashion', 'Clothing, shoes and accessories', [])
    collectibles = get_or_create_cat('Collectibles', 'Rare and vintage items', [])
    home         = get_or_create_cat('Home & Garden', 'Furniture, decor, tools', [])
    sports       = get_or_create_cat('Sports & Outdoors', 'Equipment and gear', [])

    computers = get_or_create_cat('Computers', 'Computers', ['brand','processor','ram_gb','storage_gb','condition'], electronics.category_id)
    phones    = get_or_create_cat('Phones', 'Phones', ['brand','model','storage_gb','color','condition'], electronics.category_id)
    cameras   = get_or_create_cat('Cameras', 'Cameras', ['brand','megapixels','type','condition'], electronics.category_id)
    watches   = get_or_create_cat('Watches', 'Watches', ['brand','model','case_size_mm','material','condition'], fashion.category_id)
    sneakers  = get_or_create_cat('Sneakers', 'Sneakers', ['brand','model','size_us','color','condition'], fashion.category_id)
    trading_cards = get_or_create_cat('Trading Cards', 'Trading Cards', ['sport','player','year','grade','condition'], collectibles.category_id)
    vinyl     = get_or_create_cat('Vinyl Records', 'Vinyl Records', ['artist','album','year','pressing','condition'], collectibles.category_id)
    furniture = get_or_create_cat('Furniture', 'Furniture', ['type','material','color','dimensions','condition'], home.category_id)
    bikes     = get_or_create_cat('Bicycles', 'Bicycles', ['brand','type','frame_size','color','condition'], sports.category_id)
    laptops   = get_or_create_cat('Laptops', 'Laptops', ['brand','processor','ram_gb','storage_gb','screen_size_inch','condition'], computers.category_id)
    desktops  = get_or_create_cat('Desktops', 'Desktops', ['brand','processor','ram_gb','storage_gb','gpu','condition'], computers.category_id)
    db.session.flush()

    # ── Seed users only if fresh ─────────────────────────────────
    if fresh:
        admin = User(username='admin', email='admin@buyme.com',
                     password=generate_password_hash('admin123'), role='admin')
        rep1 = User(username='support_rep', email='rep@buyme.com',
                    password=generate_password_hash('rep123'), role='customer_rep')
        seller1 = User(username='techseller', email='tech@buyme.com',
                       password=generate_password_hash('pass123'), role='buyer_seller')
        seller2 = User(username='gadgetguru', email='gadget@buyme.com',
                       password=generate_password_hash('pass123'), role='buyer_seller')
        seller3 = User(username='vintagefinds', email='vintage@buyme.com',
                       password=generate_password_hash('pass123'), role='buyer_seller')
        seller4 = User(username='sportsgear', email='sports@buyme.com',
                       password=generate_password_hash('pass123'), role='buyer_seller')
        db.session.add_all([admin, rep1, seller1, seller2, seller3, seller4])
        db.session.flush()
    else:
        # Reuse existing sellers; create new ones if missing
        def get_or_create_user(username, email, password, role):
            u = User.query.filter_by(username=username).first()
            if not u:
                u = User(username=username, email=email,
                         password=generate_password_hash(password), role=role)
                db.session.add(u)
                db.session.flush()
            return u
        seller1 = get_or_create_user('techseller',   'tech@buyme.com',    'pass123', 'buyer_seller')
        seller2 = get_or_create_user('gadgetguru',   'gadget@buyme.com',  'pass123', 'buyer_seller')
        seller3 = get_or_create_user('vintagefinds', 'vintage@buyme.com', 'pass123', 'buyer_seller')
        seller4 = get_or_create_user('sportsgear',   'sports@buyme.com',  'pass123', 'buyer_seller')

    now = datetime.utcnow()

    seed_items = [
        dict(seller_id=seller1.user_id, category_id=laptops.category_id,
            title='Apple MacBook Pro 14" M3 Pro',
            description='Barely used MacBook Pro with M3 Pro chip. Comes with original charger and box.',
            start_price=1499.00, min_price=1200.00, bid_increment=25.00,
            end_time=now + timedelta(hours=48),
            image_url='https://images.unsplash.com/photo-1517336714731-489689fd1ca8?w=600&q=80',
            attrs=[('brand','Apple'),('processor','M3 Pro'),('ram_gb','18'),('storage_gb','512'),('screen_size_inch','14'),('condition','Like New')]),
        dict(seller_id=seller2.user_id, category_id=laptops.category_id,
            title='Dell XPS 15 OLED - i9, 32GB RAM',
            description='Stunning 3.5K OLED display. Intel Core i9-13900H, NVIDIA RTX 4060, 1TB NVMe SSD.',
            start_price=1299.00, min_price=1100.00, bid_increment=20.00,
            end_time=now + timedelta(hours=36),
            image_url='https://images.unsplash.com/photo-1593642632559-0c6d3fc62b89?w=600&q=80',
            attrs=[('brand','Dell'),('processor','Intel Core i9-13900H'),('ram_gb','32'),('storage_gb','1000'),('screen_size_inch','15.6'),('condition','Good')]),
        dict(seller_id=seller2.user_id, category_id=laptops.category_id,
            title='Lenovo ThinkPad X1 Carbon Gen 11',
            description='Ultra-light business laptop 1.12kg. Intel Evo platform, 16GB LPDDR5, 512GB SSD.',
            start_price=899.00, min_price=800.00, bid_increment=15.00,
            end_time=now + timedelta(hours=18),
            image_url='https://images.unsplash.com/photo-1588872657578-7efd1f1555ed?w=600&q=80',
            attrs=[('brand','Lenovo'),('processor','Intel Core i7-1365U'),('ram_gb','16'),('storage_gb','512'),('screen_size_inch','14'),('condition','Excellent')]),
        dict(seller_id=seller2.user_id, category_id=phones.category_id,
            title='Samsung Galaxy S24 Ultra 256GB',
            description='Factory unlocked, titanium black. Includes S Pen, original box.',
            start_price=699.00, min_price=600.00, bid_increment=10.00,
            end_time=now + timedelta(hours=24),
            image_url='https://images.unsplash.com/photo-1610945265064-0e34e5519bbf?w=600&q=80',
            attrs=[('brand','Samsung'),('model','Galaxy S24 Ultra'),('storage_gb','256'),('color','Titanium Black'),('condition','Excellent')]),
        dict(seller_id=seller1.user_id, category_id=phones.category_id,
            title='iPhone 15 Pro Max 512GB Natural Titanium',
            description='Used 3 months, no scratches, always in case with screen protector.',
            start_price=999.00, min_price=900.00, bid_increment=15.00,
            end_time=now + timedelta(hours=60),
            image_url='https://images.unsplash.com/photo-1695048133142-1a20484d2569?w=600&q=80',
            attrs=[('brand','Apple'),('model','iPhone 15 Pro Max'),('storage_gb','512'),('color','Natural Titanium'),('condition','Like New')]),
        dict(seller_id=seller1.user_id, category_id=cameras.category_id,
            title='Sony A7 IV Full-Frame Mirrorless Camera',
            description='33MP full-frame sensor, 4K 60fps video. Body only, lightly used. Shutter count under 2000.',
            start_price=2199.00, min_price=2000.00, bid_increment=50.00,
            end_time=now + timedelta(hours=72),
            image_url='https://images.unsplash.com/photo-1516035069371-29a1b244cc32?w=600&q=80',
            attrs=[('brand','Sony'),('megapixels','33'),('type','Mirrorless'),('condition','Very Good')]),
        dict(seller_id=seller1.user_id, category_id=cameras.category_id,
            title='Canon EOS R5 + RF 24-70mm f/2.8L',
            description='45MP powerhouse with 8K RAW video. Includes lens, 2 batteries, and CFexpress card.',
            start_price=3499.00, min_price=3200.00, bid_increment=75.00,
            end_time=now + timedelta(hours=120),
            image_url='https://images.unsplash.com/photo-1502920917128-1aa500764cbd?w=600&q=80',
            attrs=[('brand','Canon'),('megapixels','45'),('type','Mirrorless'),('condition','Very Good')]),
        dict(seller_id=seller2.user_id, category_id=desktops.category_id,
            title='Custom Gaming PC - RTX 4090, Ryzen 9 7950X',
            description='64GB DDR5, 2TB NVMe, RTX 4090 24GB. Corsair 5000D Airflow case.',
            start_price=2999.00, min_price=2800.00, bid_increment=100.00,
            end_time=now + timedelta(hours=96),
            image_url='https://images.unsplash.com/photo-1587202372775-e229f172b9d7?w=600&q=80',
            attrs=[('brand','Custom'),('processor','AMD Ryzen 9 7950X'),('ram_gb','64'),('storage_gb','2000'),('gpu','NVIDIA RTX 4090'),('condition','Like New')]),
        dict(seller_id=seller3.user_id, category_id=watches.category_id,
            title='Rolex Submariner Date 116610LN',
            description='Classic black dial Submariner. Box and papers from 2019. Ceramic bezel insert.',
            start_price=9500.00, min_price=9000.00, bid_increment=200.00,
            end_time=now + timedelta(hours=120),
            image_url='https://images.unsplash.com/photo-1523170335258-f5ed11844a49?w=600&q=80',
            attrs=[('brand','Rolex'),('model','Submariner Date'),('case_size_mm','40'),('material','Oystersteel'),('condition','Excellent')]),
        dict(seller_id=seller3.user_id, category_id=watches.category_id,
            title='TAG Heuer Carrera Chronograph',
            description='Steel case, black dial, Cal. Heuer 02 automatic. Light wear, no scratches on crystal.',
            start_price=2800.00, min_price=2500.00, bid_increment=50.00,
            end_time=now + timedelta(hours=84),
            image_url='https://images.unsplash.com/photo-1587836374828-4dbafa94cf0e?w=600&q=80',
            attrs=[('brand','TAG Heuer'),('model','Carrera Chronograph'),('case_size_mm','44'),('material','Stainless Steel'),('condition','Very Good')]),
        dict(seller_id=seller3.user_id, category_id=sneakers.category_id,
            title='Nike Air Jordan 1 Retro High OG Chicago 2015',
            description='DS (deadstock) pair from 2015 Chicago colorway. Original box. Size US 10.',
            start_price=1200.00, min_price=1000.00, bid_increment=25.00,
            end_time=now + timedelta(hours=48),
            image_url='https://images.unsplash.com/photo-1542291026-7eec264c27ff?w=600&q=80',
            attrs=[('brand','Nike'),('model','Air Jordan 1 Retro High OG'),('size_us','10'),('color','Chicago Red/White/Black'),('condition','New')]),
        dict(seller_id=seller3.user_id, category_id=sneakers.category_id,
            title='Adidas Yeezy Boost 350 V2 Zebra Size 9',
            description='Worn twice, 9/10 condition. Comes with original box. RFID tag intact.',
            start_price=300.00, min_price=250.00, bid_increment=10.00,
            end_time=now + timedelta(hours=30),
            image_url='https://images.unsplash.com/photo-1600269452121-4f2416e55c28?w=600&q=80',
            attrs=[('brand','Adidas'),('model','Yeezy Boost 350 V2'),('size_us','9'),('color','Zebra'),('condition','Like New')]),
        dict(seller_id=seller3.user_id, category_id=trading_cards.category_id,
            title='1986 Fleer Michael Jordan Rookie Card PSA 8',
            description='Legendary MJ rookie card graded PSA 8 NM-MT. Sharp corners. Beautiful card.',
            start_price=4500.00, min_price=4000.00, bid_increment=100.00,
            end_time=now + timedelta(hours=96),
            image_url='https://images.unsplash.com/photo-1612404730960-5c71577fca11?w=600&q=80',
            attrs=[('sport','Basketball'),('player','Michael Jordan'),('year','1986'),('grade','PSA 8'),('condition','Near Mint')]),
        dict(seller_id=seller3.user_id, category_id=trading_cards.category_id,
            title='Pokemon 1st Edition Charizard Holo BGS 7.5',
            description='Base Set 1st Edition Charizard, Beckett graded 7.5. Authentic and well-centered.',
            start_price=6000.00, min_price=5500.00, bid_increment=200.00,
            end_time=now + timedelta(hours=144),
            image_url='https://images.unsplash.com/photo-1613771404784-3a5686aa2be3?w=600&q=80',
            attrs=[('sport','Pokemon TCG'),('player','Charizard'),('year','1999'),('grade','BGS 7.5'),('condition','Very Good')]),
        dict(seller_id=seller3.user_id, category_id=vinyl.category_id,
            title='The Beatles Abbey Road Original UK Press 1969',
            description='Apple Records original UK first pressing. VG+ overall, light crackle.',
            start_price=350.00, min_price=300.00, bid_increment=15.00,
            end_time=now + timedelta(hours=72),
            image_url='https://images.unsplash.com/photo-1483412033650-1015ddeb83d1?w=600&q=80',
            attrs=[('artist','The Beatles'),('album','Abbey Road'),('year','1969'),('pressing','UK First Press'),('condition','VG+')]),
        dict(seller_id=seller4.user_id, category_id=furniture.category_id,
            title='Herman Miller Aeron Chair Size B Fully Loaded',
            description='PostureFit SL, fully adjustable arms, tilt limiter. Graphite colorway. Barely used, purchased 2022.',
            start_price=600.00, min_price=550.00, bid_increment=20.00,
            end_time=now + timedelta(hours=48),
            image_url='https://images.unsplash.com/photo-1580480055273-228ff5388ef8?w=600&q=80',
            attrs=[('type','Office Chair'),('material','Mesh/Aluminum'),('color','Graphite'),('dimensions','27W x 27D x 41-45H'),('condition','Excellent')]),
        dict(seller_id=seller4.user_id, category_id=furniture.category_id,
            title='Mid-Century Modern Walnut Dining Table 72in',
            description='Solid walnut slab top with tapered legs. Seats 6-8. No scratches or stains.',
            start_price=800.00, min_price=700.00, bid_increment=25.00,
            end_time=now + timedelta(hours=96),
            image_url='https://images.unsplash.com/photo-1617806118233-18e1de247200?w=600&q=80',
            attrs=[('type','Dining Table'),('material','Solid Walnut'),('color','Natural Walnut'),('dimensions','72L x 36W x 30H'),('condition','Very Good')]),
        dict(seller_id=seller4.user_id, category_id=bikes.category_id,
            title='Trek Domane SL 6 Road Bike 54cm',
            description='Carbon frame endurance road bike. Shimano 105 Di2 groupset. Bontrager Aeolus wheels. 2023 model.',
            start_price=2400.00, min_price=2200.00, bid_increment=50.00,
            end_time=now + timedelta(hours=60),
            image_url='https://images.unsplash.com/photo-1558618666-fcd25c85cd64?w=600&q=80',
            attrs=[('brand','Trek'),('type','Road'),('frame_size','54cm'),('color','Matte Black'),('condition','Like New')]),
        dict(seller_id=seller4.user_id, category_id=bikes.category_id,
            title='Santa Cruz Hightower C GX AXS 29in MTB',
            description='Full-suspension mountain bike with SRAM GX Eagle AXS wireless. 2022 model, 150 miles.',
            start_price=3800.00, min_price=3500.00, bid_increment=100.00,
            end_time=now + timedelta(hours=80),
            image_url='https://images.unsplash.com/photo-1544191696-102dbdaeeaa0?w=600&q=80',
            attrs=[('brand','Santa Cruz'),('type','Mountain'),('frame_size','Large'),('color','Gloss Blue'),('condition','Very Good')]),
    ]

    for d in seed_items:
        attrs = d.pop('attrs')
        item = Item(current_price=d['start_price'], **d)
        db.session.add(item)
        db.session.flush()
        for name, val in attrs:
            db.session.add(ItemAttribute(item_id=item.item_id, attr_name=name, attr_value=val))

    db.session.commit()
    print('Seeded database with categories, users, and 19 sample items.')


def migrate_db():
    """Add any missing columns to existing databases without wiping data."""
    import sqlite3
    db_path = os.path.join(app.instance_path, 'buyme.db')
    if not os.path.exists(db_path):
        return
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    # Helper: check if column exists
    def has_col(table, col):
        cur.execute(f"PRAGMA table_info({table})")
        return any(row[1] == col for row in cur.fetchall())

    # Helper: check if table exists
    def has_table(table):
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,))
        return cur.fetchone() is not None

    migrations = [
        ("users",               "is_anonymous",    "INTEGER NOT NULL DEFAULT 0"),
        ("items",               "image_url",        "TEXT"),
        ("bids",                "auto_bid_limit",   "REAL"),
        ("bids",                "is_auto",          "INTEGER NOT NULL DEFAULT 0"),
        ("alerts",              "attr_filters",     "TEXT"),
    ]
    for table, col, col_def in migrations:
        if has_table(table) and not has_col(table, col):
            print(f"  Migrating: adding {table}.{col}")
            cur.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")

    # Create outbid_notifications table if missing
    if not has_table('outbid_notifications'):
        print("  Migrating: creating outbid_notifications table")
        cur.execute("""
            CREATE TABLE outbid_notifications (
                notif_id   INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER NOT NULL REFERENCES users(user_id),
                item_id    INTEGER NOT NULL REFERENCES items(item_id),
                message    VARCHAR(300),
                is_read    INTEGER NOT NULL DEFAULT 0,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)

    conn.commit()
    conn.close()
    print("Migration complete.")


if __name__ == '__main__':
    with app.app_context():
        migrate_db()
        db.create_all()
        seed_data()
    app.run(debug=True)
