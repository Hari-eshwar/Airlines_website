import os
import random
import sqlite3
from datetime import datetime, timedelta
from flask import Flask, render_template, request, redirect, url_for, session, flash, send_from_directory
from flask_cors import CORS
from werkzeug.security import generate_password_hash, check_password_hash
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

app = Flask(__name__, template_folder='templates', static_folder='static')
app.secret_key = os.getenv("SECRET_KEY", os.urandom(24))
app.config['DATABASE'] = 'flights.db'
app.config['ADMIN_DB'] = 'admin.db'
app.config['USERS_DB'] = 'users.db'
CORS(app)

MAX_BOOKING_DAYS = 365
FRONTEND_DATE_FORMAT = '%d-%m-%Y'
ADMINS = {
    "Harishwar S": generate_password_hash("Harishwar@"),
    "Suhas J": generate_password_hash("Suhas@123")
}

def get_db_connection():
    conn = sqlite3.connect(app.config['DATABASE'])
    conn.row_factory = sqlite3.Row
    return conn

def get_admin_connection():
    conn = sqlite3.connect(app.config['ADMIN_DB'])
    conn.row_factory = sqlite3.Row
    return conn

def get_user_connection():
    conn = sqlite3.connect(app.config['USERS_DB'])
    conn.row_factory = sqlite3.Row
    return conn

def validate_date(date_str):
    try:
        try:
            date = datetime.strptime(date_str, '%d-%m-%Y').date()
        except ValueError:
            date = datetime.strptime(date_str, '%Y-%m-%d').date()
        today = datetime.now().date()
        if date < today:
            return False, "Date cannot be in the past"
        if date > today + timedelta(days=MAX_BOOKING_DAYS):
            return False, f"Maximum booking window is {MAX_BOOKING_DAYS} days"
        return True, ""
    except ValueError:
        return False, "Invalid date format"

@app.context_processor
def inject_user():
    user = None
    bookings = []
    if session.get('user_id'):
        try:
            with get_user_connection() as uconn:
                user_row = uconn.execute(
                    "SELECT id, username, full_name, email, phone, passport, created_at FROM users WHERE id = ?",
                    (session['user_id'],)
                ).fetchone()
                if user_row:
                    user = dict(user_row)
            with get_db_connection() as conn:
                user_bookings = conn.execute('''
                    SELECT b.id as booking_id, b.booking_ref, b.seat_number, b.payment_amount, b.created_at,
                           f.flight_no, f.origin, f.destination, f.departure
                    FROM bookings b
                    JOIN flights f ON f.id = b.flight_id
                    WHERE b.user_id = ?
                    ORDER BY b.created_at DESC
                    LIMIT 10
                ''', (session['user_id'],)).fetchall()
                bookings = [dict(r) for r in user_bookings]
        except Exception as e:
            print("Error injecting user:", e)
    return dict(current_user=user, current_user_bookings=bookings)

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/home')
def home():
    today = datetime.now().strftime(FRONTEND_DATE_FORMAT)
    max_date = (datetime.now() + timedelta(days=MAX_BOOKING_DAYS)).strftime(FRONTEND_DATE_FORMAT)
    with get_db_connection() as conn:
        cities = conn.execute("SELECT DISTINCT origin FROM flights UNION SELECT DISTINCT destination FROM flights").fetchall()
        flights = conn.execute("SELECT * FROM flights ORDER BY departure").fetchall()
    return render_template(
        'home.html',
        min_date=today,
        max_date=max_date,
        cities=[city['origin'] for city in cities],
        flights=flights
    )

@app.route('/book-seat', methods=['POST'])
def book_seat():
    seat = request.form.get('selected_seat')
    flash(f'Seat {seat} selected. Continue to booking.', 'success')
    session['selected_seat'] = seat
    return redirect(url_for('home'))

@app.route('/search', methods=['POST'])
def search_results():
    origin = request.form.get('origin', '').strip()
    dest = request.form.get('destination', '').strip()
    date_str = request.form.get('date')

    try:
        passengers = int(request.form.get('passengers', '1'))
    except ValueError:
        flash("Invalid number of passengers", "error")
        return redirect(url_for('home'))

    valid, msg = validate_date(date_str)
    if not valid:
        flash(msg, 'error')
        return redirect(url_for('home'))

    try:
        try:
            search_date = datetime.strptime(date_str, '%d-%m-%Y').date()
        except ValueError:
            search_date = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        flash("Invalid date format", "error")
        return redirect(url_for('home'))

    with get_db_connection() as conn:
        search_date_db = search_date.strftime('%Y-%m-%d')
        flights = conn.execute('''
            SELECT * FROM flights
            WHERE LOWER(origin) = LOWER(?) AND LOWER(destination) = LOWER(?)
            AND DATE(departure) = ?
            AND seats >= ?
            ORDER BY departure
        ''', (origin, dest, search_date_db, passengers)).fetchall()

    # ✅ FIX APPLIED HERE (no redirect loop)
    if not flights:
        flash("No flights found for your search. Try changing date or cities.", "info")
        return render_template('search_results.html', flights=[], search_date=date_str,
                               origin=origin, destination=dest, passengers=passengers)

    return render_template('search_results.html', flights=flights,
                           search_date=date_str,
                           origin=origin,
                           destination=dest,
                           passengers=passengers)

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email_or_username = request.form.get('email_or_username')
        password = request.form.get('password')
        with get_user_connection() as uconn:
            user = uconn.execute(
                "SELECT id, username, email, password_hash FROM users WHERE email = ? OR username = ?",
                (email_or_username, email_or_username)
            ).fetchone()
            if user and check_password_hash(user['password_hash'], password):
                session['user_id'] = user['id']
                flash('Login successful!', 'success')
                next_url = request.args.get('next')
                if next_url:
                    return redirect(next_url)
                return redirect(url_for('home'))
            else:
                flash('Invalid credentials', 'error')
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form.get('username')
        full_name = request.form.get('full_name')
        email = request.form.get('email')
        phone = request.form.get('phone')
        passport = request.form.get('passport')
        password = request.form.get('password')
        password2 = request.form.get('password2')
        
        if password != password2:
            flash('Passwords do not match', 'error')
            return redirect(url_for('register'))
        
        password_hash = generate_password_hash(password)
        try:
            with get_user_connection() as uconn:
                uconn.execute(
                    "INSERT INTO users (username, full_name, email, phone, passport, password_hash) VALUES (?, ?, ?, ?, ?, ?)",
                    (username, full_name, email, phone, passport, password_hash)
                )
                uconn.commit()
            flash('Registration successful! Please login.', 'success')
            return redirect(url_for('login'))
        except sqlite3.IntegrityError:
            flash('Username or email already exists', 'error')
    return render_template('register.html')

@app.route('/logout')
def logout():
    session.pop('user_id', None)
    flash('Logged out successfully', 'success')
    return redirect(url_for('home'))

@app.route('/book/<int:flight_id>', methods=['GET', 'POST'])
def book(flight_id):
    if not session.get('user_id'):
        flash('Please login to book a flight', 'error')
        return redirect(url_for('login', next=request.url))
    
    with get_db_connection() as conn:
        flight = conn.execute("SELECT * FROM flights WHERE id = ?", (flight_id,)).fetchone()
        if not flight:
            flash('Flight not found', 'error')
            return redirect(url_for('home'))
        
        if request.method == 'POST':
            full_name = request.form.get('full_name')
            email = request.form.get('email')
            phone = request.form.get('phone')
            passport = request.form.get('passport')
            seat_number = request.form.get('seat_number')
            card_number = request.form.get('card_number', '')
            payment_amount = flight['price']
            
            # Extract last 4 digits of card
            card_last4 = card_number[-4:] if len(card_number) >= 4 else '0000'
            
            # Generate booking ref
            booking_ref = f"CS{random.randint(100000, 999999)}"
            
            # Insert booking
            cursor = conn.execute(
                "INSERT INTO bookings (user_id, flight_id, booking_ref, seat_number, payment_amount) VALUES (?, ?, ?, ?, ?)",
                (session['user_id'], flight_id, booking_ref, seat_number, payment_amount)
            )
            booking_id = cursor.lastrowid
            
            # Insert payment (assuming successful)
            with get_admin_connection() as aconn:
                aconn.execute(
                    "INSERT INTO payments (booking_ref, amount, card_last4, status) VALUES (?, ?, ?, 'completed')",
                    (booking_ref, payment_amount, card_last4)
                )
                aconn.commit()
            
            # Update seats
            conn.execute("UPDATE flights SET seats = seats - 1 WHERE id = ?", (flight_id,))
            conn.commit()
            
            # Generate PDF ticket
            generate_ticket_pdf(booking_id)
            
            flash('Booking confirmed!', 'success')
            return redirect(url_for('booking_confirmation', booking_id=booking_id))
        
        # For GET, show booking form
        # Get all booked seats for this flight
        booked_seats_query = conn.execute(
            "SELECT seat_number FROM bookings WHERE flight_id = ? AND seat_number IS NOT NULL",
            (flight_id,)
        ).fetchall()
        booked_seat_list = [seat['seat_number'] for seat in booked_seats_query] if booked_seats_query else []
        
        # Debug: Print booked seats to console
        if booked_seat_list:
            print(f"Flight {flight_id} - Booked seats: {booked_seat_list}")
        
        return render_template('booking_form.html', flight=flight, booked_seats=booked_seat_list)

@app.route('/booking_confirmation/<int:booking_id>')
def booking_confirmation(booking_id):
    with get_db_connection() as conn:
        booking = conn.execute('''
            SELECT b.*, f.flight_no, f.origin, f.destination, f.departure
            FROM bookings b
            JOIN flights f ON f.id = b.flight_id
            WHERE b.id = ?
        ''', (booking_id,)).fetchone()
    return render_template('booking_confirmation.html', booking=booking)

@app.route('/download_ticket/<int:booking_id>')
def download_ticket(booking_id):
    # Assuming PDF is generated, send it
    ticket_path = f"tickets/ticket_{booking_id}.pdf"
    if os.path.exists(ticket_path):
        return send_from_directory('tickets', f"ticket_{booking_id}.pdf", as_attachment=True)
    else:
        flash('Ticket not found', 'error')
        return redirect(url_for('home'))

def generate_ticket_pdf(booking_id):
    # Simple PDF generation
    with get_db_connection() as conn:
        booking = conn.execute('''
            SELECT b.*, f.flight_no, f.origin, f.destination, f.departure, f.price
            FROM bookings b
            JOIN flights f ON f.id = b.flight_id
            WHERE b.id = ?
        ''', (booking_id,)).fetchone()
    
    # Get user info from users database
    with get_user_connection() as uconn:
        user = uconn.execute(
            "SELECT full_name, email, phone, passport FROM users WHERE id = ?",
            (booking['user_id'],)
        ).fetchone()
    
    if not booking or not user:
        return
    
    c = canvas.Canvas(f"tickets/ticket_{booking_id}.pdf", pagesize=letter)
    c.drawString(100, 750, f"Booking Reference: {booking['booking_ref']}")
    c.drawString(100, 730, f"Flight: {booking['flight_no']}")
    c.drawString(100, 710, f"From: {booking['origin']} To: {booking['destination']}")
    c.drawString(100, 690, f"Departure: {booking['departure']}")
    c.drawString(100, 670, f"Seat: {booking['seat_number']}")
    c.drawString(100, 650, f"Passenger: {user['full_name']}")
    c.drawString(100, 630, f"Email: {user['email']}")
    c.drawString(100, 610, f"Phone: {user['phone']}")
    c.drawString(100, 590, f"Passport: {user['passport']}")
    c.drawString(100, 570, f"Amount Paid: ${booking['price']}")
    c.save()

@app.route('/admin_login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        if username in ADMINS and check_password_hash(ADMINS[username], password):
            session['admin'] = username
            return redirect(url_for('admin_dashboard'))
        else:
            flash('Invalid admin credentials', 'error')
    return render_template('admin_login.html')

@app.route('/admin_dashboard')
def admin_dashboard():
    if not session.get('admin'):
        return redirect(url_for('admin_login'))
    
    # Get flight and booking stats from flights database
    with get_db_connection() as conn:
        total_flights = conn.execute("SELECT COUNT(*) as count FROM flights").fetchone()['count']
        total_bookings = conn.execute("SELECT COUNT(*) as count FROM bookings").fetchone()['count']
        
        # Get recent bookings with flight info
        recent_bookings_raw = conn.execute('''
            SELECT b.id, b.booking_ref, b.payment_amount, b.created_at
            FROM bookings b
            ORDER BY b.created_at DESC
            LIMIT 10
        ''').fetchall()
    
    # Get user stats from users database
    with get_user_connection() as uconn:
        total_users = uconn.execute("SELECT COUNT(*) as count FROM users").fetchone()['count']
    
    # Get payment stats and admin logs
    with get_admin_connection() as aconn:
        total_revenue = aconn.execute("SELECT SUM(amount) as total FROM payments WHERE status = 'completed'").fetchone()['total'] or 0
        admin_logs = aconn.execute("SELECT * FROM admin_logs ORDER BY timestamp DESC LIMIT 10").fetchall()
        
        # Get payment details for bookings
        bookings = []
        for booking in recent_bookings_raw:
            payment = aconn.execute(
                "SELECT amount, card_last4, payment_date, status FROM payments WHERE booking_ref = ?",
                (booking['booking_ref'],)
            ).fetchone()
            
            booking_dict = dict(booking)
            if payment:
                booking_dict['amount'] = payment['amount']
                booking_dict['card_last4'] = payment['card_last4']
                booking_dict['payment_date'] = payment['payment_date']
                booking_dict['status'] = payment['status']
            else:
                booking_dict['amount'] = booking['payment_amount']
                booking_dict['card_last4'] = 'N/A'
                booking_dict['payment_date'] = booking['created_at']
                booking_dict['status'] = 'pending'
            
            bookings.append(booking_dict)
    
    # Prepare stats dictionary for template
    stats = {
        'flights': total_flights,
        'bookings': total_bookings,
        'users': total_users,
        'revenue': total_revenue
    }
    
    return render_template('admin_dashboard.html', 
                           admin=session['admin'],
                           stats=stats,
                           bookings=bookings,
                           admin_logs=admin_logs)

@app.route('/admin_logout')
def admin_logout():
    session.pop('admin', None)
    flash('Admin logged out', 'success')
    return redirect(url_for('admin_login'))

@app.route('/flights')
def flights():
    with get_db_connection() as conn:
        flights = conn.execute("SELECT * FROM flights ORDER BY departure").fetchall()
    return render_template('flights.html', flights=flights)

# باقي code unchanged...

if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5000))
    os.makedirs('templates', exist_ok=True)
    os.makedirs('static', exist_ok=True)
    os.makedirs('tickets', exist_ok=True)
    app.run(host="0.0.0.0", port=8080, debug=True)