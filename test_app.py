import os

os.environ['BUYME_DATABASE_URI'] = 'sqlite:///:memory:'

from datetime import datetime, timedelta

from app import Bid, Item, User, app, db, seed_data


def test_late_bid_is_rejected():
    with app.app_context():
        # 1. Make an auction that has already ended
        db.create_all()
        seed_data()
        item = Item.query.filter(Item.title.like('Lenovo%')).first()
        item.end_time = datetime.utcnow() - timedelta(minutes=5)
        db.session.commit()
        item_id = item.item_id

    # 2. Log in and try to bid on it
    client = app.test_client()
    client.post('/login', data={'username': 'techseller', 'password': 'pass123'})
    client.post(f'/item/{item_id}/bid', data={'bid_amount': 950})

    # 3. Check that no bid was saved
    with app.app_context():
        assert Bid.query.filter_by(item_id=item_id).count() == 0


def test_rep_cannot_edit_admin():
    with app.app_context():
        db.create_all()
        seed_data()
        admin_id = User.query.filter_by(username='admin').first().user_id
        seller_id = User.query.filter_by(username='techseller').first().user_id

    # Log in as a customer rep
    client = app.test_client()
    client.post('/login', data={'username': 'support_rep', 'password': 'rep123'})

    # The admin page sends the rep away (302), a normal user's page opens (200)
    assert client.get(f'/rep/user/{admin_id}/edit').status_code == 302
    assert client.get(f'/rep/user/{seller_id}/edit').status_code == 200


def test_auto_bid_stops_at_the_maximum():
    with app.app_context():
        db.create_all()
        seed_data()
        item_id = Item.query.filter(Item.title.like('Google%')).first().item_id

    # Two buyers bid, each with a secret maximum
    for name, bid, maximum in [('vintagefinds', 509, 550), ('sportsgear', 519, 600)]:
        client = app.test_client()
        client.post('/login', data={'username': name, 'password': 'pass123'})
        client.post(f'/item/{item_id}/bid',
                    data={'bid_amount': bid, 'auto_bid_limit': maximum})

    # sportsgear wins at 559, and vintagefinds never goes above 550
    with app.app_context():
        bids = Bid.query.filter_by(item_id=item_id).order_by(Bid.amount.desc()).all()
        assert bids[0].bidder.username == 'sportsgear'
        assert bids[0].amount == 559
        assert all(b.amount <= 550 for b in bids if b.bidder.username == 'vintagefinds')