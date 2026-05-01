# BuyMe – CS 527 Auction System

## Setup

### 1. MySQL
```bash
mysql -u root -p < setup.sql
```
Or manually create the database:
```sql
CREATE DATABASE buyme;
```
Update the connection string in `app.py` if needed:
```python
app.config['SQLALCHEMY_DATABASE_URI'] = 'mysql+pymysql://root:YOUR_PASSWORD@localhost/buyme'
```

### 2. Python dependencies
```bash
pip install -r requirements.txt
```

### 3. Run
```bash
python app.py
```
Visit http://localhost:5000

## Default admin account
- Username: `admin`
- Password: `admin123`

Change this immediately in production.

## Categories seeded
Electronics
├── Computers
│   ├── Laptops  (brand, processor, ram_gb, storage_gb, screen_size_inch, condition)
│   └── Desktops (brand, processor, ram_gb, storage_gb, gpu, condition)
├── Phones       (brand, model, storage_gb, color, condition)
└── Cameras      (brand, megapixels, type, condition)

## User roles
- `buyer_seller` — default, can list items and place bids
- `customer_rep` — can edit users, remove bids, remove listings
- `admin` — can create reps, view sales reports

## Project structure
```
buyme/
├── app.py              # Flask app, all routes, models
├── requirements.txt
├── setup.sql
├── templates/
│   ├── base.html
│   ├── index.html
│   ├── search.html
│   ├── item_detail.html
│   ├── new_item.html
│   ├── login.html
│   ├── register.html
│   ├── profile.html
│   ├── rep_dashboard.html
│   ├── rep_edit_user.html
│   └── admin_dashboard.html
└── static/
    ├── css/style.css
    └── js/main.js
```
