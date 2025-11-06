from flask import Flask, render_template, request, redirect, url_for, flash, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, login_user, logout_user, login_required, current_user, UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime
from config import Config
from flask_socketio import SocketIO, join_room, leave_room, emit

# ------------------ APP & DB SETUP ------------------
app = Flask(__name__)
app.config.from_object(Config)

db = SQLAlchemy(app)
socketio = SocketIO(app, cors_allowed_origins="*")
login_manager = LoginManager(app)
login_manager.login_view = 'login'

# ------------------ MANY-TO-MANY TABLE ------------------
board_collaborators = db.Table(
    'board_collaborators',
    db.Column('board_id', db.Integer, db.ForeignKey('board.id', ondelete="CASCADE"), primary_key=True),
    db.Column('user_id', db.Integer, db.ForeignKey('users.id', ondelete="CASCADE"), primary_key=True)
)

# ------------------ MODELS ------------------
class User(UserMixin, db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    boards = db.relationship('Board', backref='owner', lazy=True, cascade="all, delete")
    activities = db.relationship('BoardActivity', backref='user', lazy=True, cascade="all, delete")

class Board(db.Model):
    __tablename__ = 'board'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete="CASCADE"), nullable=False)
    lists = db.relationship('List', backref='board', cascade="all, delete", lazy=True)
    collaborators = db.relationship('User', secondary=board_collaborators, backref='shared_boards', lazy='subquery')
    activities = db.relationship('BoardActivity', backref='board', lazy=True, cascade="all, delete")

class List(db.Model):
    __tablename__ = 'list'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    board_id = db.Column(db.Integer, db.ForeignKey('board.id', ondelete="CASCADE"), nullable=False)
    cards = db.relationship('Card', backref='list', cascade="all, delete", lazy=True, order_by="Card.position")

class Card(db.Model):
    __tablename__ = 'card'
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=True)
    position = db.Column(db.Integer, default=0)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    list_id = db.Column(db.Integer, db.ForeignKey('list.id', ondelete="CASCADE"), nullable=False)

class BoardActivity(db.Model):
    __tablename__ = 'board_activity'
    id = db.Column(db.Integer, primary_key=True)
    board_id = db.Column(db.Integer, db.ForeignKey('board.id', ondelete="CASCADE"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete="CASCADE"), nullable=False)
    action = db.Column(db.String(200), nullable=False)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)

# ------------------ LOGIN MANAGEMENT ------------------
@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# ------------------ HELPER FUNCTION ------------------
def log_activity(board_id, user_id, action):
    activity = BoardActivity(board_id=board_id, user_id=user_id, action=action)
    db.session.add(activity)
    db.session.commit()
    socketio.emit('new_activity', {
        'board_id': board_id,
        'user': User.query.get(user_id).username,
        'action': action,
        'timestamp': activity.timestamp.strftime("%Y-%m-%d %H:%M:%S")
    }, room=f'board_{board_id}')

# ------------------ ROUTES ------------------
@app.route('/')
def home():
    return redirect(url_for('login'))

# ------------------ AUTH ------------------
@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        uname = request.form['username']
        pwd = request.form['password']

        if User.query.filter_by(username=uname).first():
            flash('Username already exists!')
            return redirect(url_for('register'))

        hashed_pwd = generate_password_hash(pwd)
        new_user = User(username=uname, password=hashed_pwd)
        db.session.add(new_user)
        db.session.commit()
        flash('Registration successful! Please login.')
        return redirect(url_for('login'))

    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        uname = request.form['username']
        pwd = request.form['password']
        user = User.query.filter_by(username=uname).first()

        if user and check_password_hash(user.password, pwd):
            login_user(user)
            return redirect(url_for('dashboard'))
        else:
            flash('Invalid credentials!')
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    flash('You have been logged out.')
    return redirect(url_for('login'))

# ------------------ DASHBOARD ------------------
@app.route('/dashboard')
@login_required
def dashboard():
    owned = Board.query.filter_by(user_id=current_user.id).all()
    shared = current_user.shared_boards
    boards = owned + shared
    return render_template('dashboard.html', boards=boards)

# ------------------ BOARD CRUD ------------------
@app.route('/create_board', methods=['POST'])
@login_required
def create_board():
    name = request.form['board_name']
    new_board = Board(name=name, user_id=current_user.id)
    db.session.add(new_board)
    db.session.commit()
    log_activity(new_board.id, current_user.id, f"Created board '{name}'")
    flash("✅ Board created successfully!")
    socketio.emit('refresh_dashboard', broadcast=True)
    return redirect(url_for('dashboard'))

@app.route('/update_board/<int:board_id>', methods=['POST'])
@login_required
def update_board(board_id):
    board = Board.query.get_or_404(board_id)
    if board.owner.id != current_user.id:
        flash("⚠️ Unauthorized action.")
        return redirect(url_for('dashboard'))
    old_name = board.name
    board.name = request.form['board_name']
    db.session.commit()
    log_activity(board.id, current_user.id, f"Renamed board from '{old_name}' to '{board.name}'")
    flash("✅ Board renamed successfully!")
    socketio.emit('refresh_dashboard', broadcast=True)
    return redirect(url_for('dashboard'))

@app.route('/delete_board/<int:board_id>', methods=['POST'])
@login_required
def delete_board(board_id):
    board = Board.query.get_or_404(board_id)
    if board.owner.id != current_user.id:
        flash("⚠️ Unauthorized action.")
        return redirect(url_for('dashboard'))
    board_name = board.name
    db.session.delete(board)
    db.session.commit()
    log_activity(board_id, current_user.id, f"Deleted board '{board_name}'")
    flash("🗑️ Board deleted successfully!")
    socketio.emit('refresh_dashboard', broadcast=True)
    return redirect(url_for('dashboard'))

# ------------------ VIEW BOARD ------------------
@app.route('/board/<int:board_id>')
@login_required
def view_board(board_id):
    board = Board.query.get_or_404(board_id)
    if board.owner.id != current_user.id and current_user not in board.collaborators:
        flash("Access denied.")
        return redirect(url_for('dashboard'))
    lists = List.query.filter_by(board_id=board.id).all()
    activities = BoardActivity.query.filter_by(board_id=board.id).order_by(BoardActivity.timestamp.desc()).all()
    return render_template('board.html', board=board, lists=lists, activities=activities)

# ------------------ CLEAR ACTIVITY HISTORY ------------------
@app.route('/clear_history/<int:board_id>', methods=['POST'])
@login_required
def clear_history(board_id):
    board = Board.query.get_or_404(board_id)
    if board.owner.id != current_user.id:
        flash("⚠️ Only the board owner can clear activity history.")
        return redirect(url_for('view_board', board_id=board_id))
    
    BoardActivity.query.filter_by(board_id=board_id).delete()
    db.session.commit()
    flash("🗑️ Activity history cleared successfully!")
    socketio.emit('refresh_board', {'board_id': board_id}, room=f'board_{board_id}')
    return redirect(url_for('view_board', board_id=board_id))

# ------------------ COLLABORATORS ------------------
@app.route('/add_collaborator/<int:board_id>', methods=['POST'])
@login_required
def add_collaborator(board_id):
    board = Board.query.get_or_404(board_id)
    if board.owner.id != current_user.id:
        flash("Only board owners can add collaborators.")
        return redirect(url_for('view_board', board_id=board_id))

    username = request.form['username'].strip()
    user = User.query.filter_by(username=username).first()

    if not user:
        flash("❌ User not found!")
    elif user == board.owner or user in board.collaborators:
        flash("⚠️ User is already a collaborator or owner.")
    else:
        board.collaborators.append(user)
        db.session.commit()
        log_activity(board_id, current_user.id, f"Added collaborator '{username}'")
        flash(f"✅ {username} added as collaborator!")
        socketio.emit('refresh_board', {'board_id': board_id}, room=f'board_{board_id}')

    return redirect(url_for('view_board', board_id=board_id))

# ------------------ LIST CRUD ------------------
@app.route('/add_list/<int:board_id>', methods=['POST'])
@login_required
def add_list(board_id):
    name = request.form['list_name']
    new_list = List(name=name, board_id=board_id)
    db.session.add(new_list)
    db.session.commit()
    log_activity(board_id, current_user.id, f"Added list '{name}'")
    flash("✅ List added successfully!")
    socketio.emit('refresh_board', {'board_id': board_id}, room=f'board_{board_id}')
    return redirect(url_for('view_board', board_id=board_id))

@app.route('/update_list/<int:list_id>', methods=['POST'])
@login_required
def update_list(list_id):
    list_item = List.query.get_or_404(list_id)
    old_name = list_item.name
    list_item.name = request.form['list_name']
    db.session.commit()
    log_activity(list_item.board_id, current_user.id, f"Renamed list from '{old_name}' to '{list_item.name}'")
    flash("✅ List updated successfully!")
    socketio.emit('refresh_board', {'board_id': list_item.board_id}, room=f'board_{list_item.board_id}')
    return redirect(url_for('view_board', board_id=list_item.board_id))

@app.route('/delete_list/<int:list_id>', methods=['POST'])
@login_required
def delete_list(list_id):
    list_item = List.query.get_or_404(list_id)
    board_id = list_item.board_id
    list_name = list_item.name
    db.session.delete(list_item)
    db.session.commit()
    log_activity(board_id, current_user.id, f"Deleted list '{list_name}'")
    flash("🗑️ List deleted successfully!")
    socketio.emit('refresh_board', {'board_id': board_id}, room=f'board_{board_id}')
    return redirect(url_for('view_board', board_id=board_id))

# ------------------ CARD CRUD ------------------
@app.route('/add_card/<int:list_id>', methods=['POST'])
@login_required
def add_card(list_id):
    title = request.form['card_title']
    description = request.form.get('card_description', '')
    new_card = Card(title=title, description=description, list_id=list_id)
    db.session.add(new_card)
    db.session.commit()
    log_activity(new_card.list.board_id, current_user.id, f"Added card '{title}' to list '{new_card.list.name}'")
    flash("✅ Card added successfully!")
    socketio.emit('refresh_board', {'board_id': new_card.list.board_id}, room=f'board_{new_card.list.board_id}')
    return redirect(url_for('view_board', board_id=new_card.list.board_id))

@app.route('/update_card/<int:card_id>', methods=['POST'])
@login_required
def update_card(card_id):
    card = Card.query.get_or_404(card_id)
    old_title = card.title
    card.title = request.form.get('card_title', card.title)
    card.description = request.form.get('card_description', card.description)
    db.session.commit()
    log_activity(card.list.board_id, current_user.id, f"Updated card '{old_title}' to '{card.title}'")
    flash("✅ Card updated successfully!")
    socketio.emit('refresh_board', {'board_id': card.list.board_id}, room=f'board_{card.list.board_id}')
    return redirect(url_for('view_board', board_id=card.list.board_id))

@app.route('/delete_card/<int:card_id>', methods=['POST'])
@login_required
def delete_card(card_id):
    card = Card.query.get_or_404(card_id)
    board_id = card.list.board_id
    card_title = card.title
    db.session.delete(card)
    db.session.commit()
    log_activity(board_id, current_user.id, f"Deleted card '{card_title}'")
    flash("🗑️ Card deleted successfully!")
    socketio.emit('refresh_board', {'board_id': board_id}, room=f'board_{board_id}')
    return redirect(url_for('view_board', board_id=board_id))

# ------------------ CARD MOVE ------------------
@app.route('/move_card/<int:card_id>/<int:new_list_id>', methods=['POST'])
@login_required
def move_card(card_id, new_list_id):
    data = request.get_json()
    new_position = data.get('new_position', 0)
    card = Card.query.get_or_404(card_id)
    new_list = List.query.get_or_404(new_list_id)

    if new_list.board.owner.id != current_user.id and current_user not in new_list.board.collaborators:
        return jsonify({"error": "Unauthorized"}), 403

    old_list_name = card.list.name
    card.list_id = new_list_id
    card.position = new_position
    db.session.commit()

    log_activity(new_list.board_id, current_user.id, f"Moved card '{card.title}' from '{old_list_name}' to '{new_list.name}'")

    socketio.emit('card_moved', {
        'card_id': card.id,
        'new_list_id': new_list_id,
        'board_id': new_list.board_id
    }, room=f'board_{new_list.board_id}')

    return jsonify({"message": "Card moved successfully"}), 200

# ------------------ SOCKET.IO EVENTS ------------------
@socketio.on('join_board')
def handle_join(data):
    room = f"board_{data['board_id']}"
    join_room(room)
    print(f"🟢 Joined {room}")

@socketio.on('leave_board')
def handle_leave(data):
    room = f"board_{data['board_id']}"
    leave_room(room)
    print(f"🔴 Left {room}")

# ------------------ RUN ------------------
if __name__ == '__main__':
    with app.app_context():
        db.create_all()
        print("✅ Database ready with real-time collaboration and Board/Task History.")
    socketio.run(app, debug=True)
