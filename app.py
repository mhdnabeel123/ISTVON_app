import os
import json
import requests
from flask import Flask, render_template, request, redirect, url_for, flash
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, SubmitField, BooleanField
from wtforms.validators import DataRequired, Length, Email, EqualTo, ValidationError
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from PIL import Image
import pytesseract
import fitz  # PyMuPDF
import docx
import click # <-- NEW IMPORT
import subprocess
import tempfile
import traceback

# --- App Initialization and Configuration ---
app = Flask(__name__)
app.config['SECRET_KEY'] = 'a-very-secret-key-you-should-change'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///project.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
UPLOAD_FOLDER = 'uploads'
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
db = SQLAlchemy(app)

# --- Flask-Login Configuration ---
login_manager = LoginManager(app)
login_manager.login_view = 'login'
login_manager.login_message_category = 'info'
login_manager.login_message = 'Please log in to access this page.'

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# --- Database Models (No changes here) ---
class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(128), nullable=False)
    conversations = db.relationship('Conversation', backref='author', lazy=True)

    def set_password(self, password):
        # Use PBKDF2-SHA256 which doesn't require hashlib.scrypt (more portable)
        self.password_hash = generate_password_hash(password, method='pbkdf2:sha256')

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class Conversation(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(120), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    prompts = db.relationship('PromptLog', backref='conversation', lazy=True, cascade="all, delete-orphan")

class PromptLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    original_prompt = db.Column(db.Text, nullable=False)
    istvon_json = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(10), nullable=False)
    conversation_id = db.Column(db.Integer, db.ForeignKey('conversation.id'), nullable=False)
    # Existing DB already has user_id (NOT NULL). Map it in the model so inserts work.
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    user = db.relationship('User', backref='prompts')

# --- Forms (No changes here) ---
class RegistrationForm(FlaskForm):
    # ... (code for RegistrationForm is the same)
    username = StringField('Username', validators=[DataRequired(), Length(min=2, max=20)])
    email = StringField('Email', validators=[DataRequired(), Email()])
    password = PasswordField('Password', validators=[DataRequired(), Length(min=6)])
    confirm_password = PasswordField('Confirm Password', validators=[DataRequired(), EqualTo('password')])
    submit = SubmitField('Create Account')
    def validate_username(self, username):
        if User.query.filter_by(username=username.data).first():
            raise ValidationError('That username is taken.')
    def validate_email(self, email):
        if User.query.filter_by(email=email.data).first():
            raise ValidationError('That email is already in use.')
class LoginForm(FlaskForm):
    # ... (code for LoginForm is the same)
    email = StringField('Email', validators=[DataRequired(), Email()])
    password = PasswordField('Password', validators=[DataRequired()])
    remember = BooleanField('Keep me signed in')
    submit = SubmitField('Sign In')


# --- NEW: Custom Command to Create Database ---
@app.cli.command("init-db")
def init_db_command():
    """Creates the database tables."""
    db.create_all()
    click.echo("Initialized the database.")


@app.cli.command("migrate-add-email")
def migrate_add_email():
    """Add the 'email' column to the user table if it does not exist.

    This is a small, safe migration helper for local development. It uses
    SQLite ALTER TABLE to add the column only when missing. For production
    apps use Alembic or a proper migration tool.
    """
    # Check whether the column exists using a connection
    from sqlalchemy import text
    with db.engine.connect() as conn:
        res = conn.execute(text("PRAGMA table_info('user')")).fetchall()
    cols = [r[1] for r in res]
    if 'email' in cols:
        click.echo("Column 'email' already exists on user table.")
        return

    # Add the column with a default empty string and make it nullable
    try:
        # Use a transaction for DDL
        with db.engine.begin() as conn:
            conn.execute(text("ALTER TABLE user ADD COLUMN email VARCHAR(120);") )
        click.echo("Added 'email' column to user table. Be sure to backfill values as needed.")
    except Exception as e:
        click.echo(f"Failed to add 'email' column: {e}")


@app.cli.command("migrate-add-conversation-id")
def migrate_add_conversation_id():
    """Add the 'conversation_id' column to prompt_log if it does not exist.

    Small helper for local development. For production use Alembic migrations.
    """
    from sqlalchemy import text
    with db.engine.connect() as conn:
        res = conn.execute(text("PRAGMA table_info('prompt_log')")).fetchall()
    cols = [r[1] for r in res]
    if 'conversation_id' in cols:
        click.echo("Column 'conversation_id' already exists on prompt_log table.")
        return

    try:
        # SQLite cannot add a foreign key with ALTER TABLE. We'll add the column only.
        with db.engine.begin() as conn:
            conn.execute(text("ALTER TABLE prompt_log ADD COLUMN conversation_id INTEGER;"))
        click.echo("Added 'conversation_id' column to prompt_log table. Note: foreign key not enforced automatically on ALTER TABLE for SQLite.")
    except Exception as e:
        click.echo(f"Failed to add 'conversation_id' column: {e}")

# --- All Routes (No changes here) ---
@app.route('/login', methods=['GET', 'POST'])
def login():
    # ... (code for login route is the same)
    if current_user.is_authenticated: return redirect(url_for('new_chat'))
    form = LoginForm()
    if form.validate_on_submit():
        user = User.query.filter_by(email=form.email.data).first()
        if user and user.check_password(form.password.data):
            login_user(user, remember=form.remember.data)
            next_page = request.args.get('next')
            return redirect(next_page) if next_page else redirect(url_for('new_chat'))
        else:
            flash('Login Unsuccessful. Please check email and password.', 'danger')
    return render_template('login.html', title='Login', form=form)


@app.route('/register', methods=['GET', 'POST'])
def register():
    # ... (code for register route is the same)
    if current_user.is_authenticated: return redirect(url_for('new_chat'))
    form = RegistrationForm()
    if form.validate_on_submit():
        user = User(username=form.username.data, email=form.email.data)
        user.set_password(form.password.data)
        db.session.add(user)
        db.session.commit()
        flash('Your account has been created! You can now log in.', 'success')
        return redirect(url_for('login'))
    return render_template('register.html', title='Register', form=form)

@app.route('/logout')
def logout():
    # ... (code for logout route is the same)
    logout_user()
    return redirect(url_for('login'))


@app.route('/oauth/google')
def oauth_google_start():
    """Start Google OAuth2 flow. Requires these env vars:
    - GOOGLE_CLIENT_ID
    - OAUTH_REDIRECT_URI (e.g., https://your-domain.com/oauth/google/callback)

    This route redirects the browser to Google's OAuth consent screen.
    """
    client_id = os.environ.get('GOOGLE_CLIENT_ID')
    redirect_uri = os.environ.get('OAUTH_REDIRECT_URI')
    if not client_id or not redirect_uri:
        flash('Google OAuth is not configured on the server. Set GOOGLE_CLIENT_ID and OAUTH_REDIRECT_URI.', 'danger')
        return redirect(url_for('login'))

    scope = 'openid email profile'
    state = 'state-token'  # TODO: generate and store a CSRF-protected state per session
    auth_url = (
        'https://accounts.google.com/o/oauth2/v2/auth'
        f'?response_type=code&client_id={client_id}&redirect_uri={redirect_uri}&scope={scope}&state={state}&access_type=offline&prompt=consent'
    )
    return redirect(auth_url)


@app.route('/oauth/google/callback')
def oauth_google_callback():
    """Handle Google OAuth callback. Exchanges `code` for tokens.

    Requires GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET and OAUTH_REDIRECT_URI env vars.
    This implementation is a minimal example — in production you must verify state,
    store tokens securely, and link or create a local user account.
    """
    code = request.args.get('code')
    if not code:
        flash('No code provided by Google OAuth.', 'danger')
        return redirect(url_for('login'))

    client_id = os.environ.get('GOOGLE_CLIENT_ID')
    client_secret = os.environ.get('GOOGLE_CLIENT_SECRET')
    redirect_uri = os.environ.get('OAUTH_REDIRECT_URI')
    if not client_id or not client_secret or not redirect_uri:
        flash('Google OAuth is not fully configured.', 'danger')
        return redirect(url_for('login'))

    token_url = 'https://oauth2.googleapis.com/token'
    data = {
        'code': code,
        'client_id': client_id,
        'client_secret': client_secret,
        'redirect_uri': redirect_uri,
        'grant_type': 'authorization_code'
    }
    try:
        token_resp = requests.post(token_url, data=data, timeout=30)
        token_resp.raise_for_status()
        tokens = token_resp.json()
        # tokens include access_token, id_token, refresh_token (if requested)
        id_token = tokens.get('id_token')
        # In production: validate id_token, extract user info, create/login local user
        flash('Google login successful (stub). Implement user linking in server code.', 'success')
        return redirect(url_for('new_chat'))
    except Exception as e:
        flash(f'Error during Google OAuth token exchange: {e}', 'danger')
        return redirect(url_for('login'))


@app.route('/upload-audio', methods=['POST'])
@login_required
def upload_audio():
    # Accept audio blob, save it, and (optionally) call a transcription service.
    audio = request.files.get('audio')
    if not audio:
        return {'error': 'no audio provided'}, 400
    filename = secure_filename(audio.filename or 'recording.webm')
    save_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
    os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
    audio.save(save_path)
    print(f"[upload-audio] saved audio to {save_path} size={os.path.getsize(save_path)}")
    # Try to transcribe using installed backends (best-effort). The server
    # will attempt faster_whisper -> whisper -> SpeechRecognition(Google).
    try:
        transcript = transcribe_audio(save_path)
    except Exception as e:
        print('[upload-audio] transcription error:', e)
        traceback.print_exc()
        transcript = None

    if not transcript:
        # Provide a helpful message when transcription could not be produced.
        return {'transcript': '', 'error': 'transcription not available. Install whisper/faster-whisper or enable SpeechRecognition with ffmpeg.'}
    return {'transcript': transcript}


def transcribe_audio(path):
    """Best-effort transcription helper.

    Tries faster_whisper, then whisper, then SpeechRecognition (Google).
    Returns the transcribed text or None on failure.
    """
    # 1) faster_whisper (if available)
    try:
        from faster_whisper import WhisperModel
        print('[transcribe] using faster_whisper')
        model_size = os.environ.get('WHISPER_MODEL', 'small')
        # keep device CPU by default; if CUDA available, faster_whisper will use it if configured
        model = WhisperModel(model_size, device='cpu', compute_type='int8')
        segments, info = model.transcribe(path, beam_size=5)
        text = ' '.join([s.text for s in segments]).strip()
        if text:
            return text
    except Exception as e:
        print('[transcribe] faster_whisper not available or failed:', e)

    # 2) openai/whisper (if available)
    try:
        import whisper
        print('[transcribe] using openai whisper')
        model_size = os.environ.get('WHISPER_MODEL', 'small')
        model = whisper.load_model(model_size)
        result = model.transcribe(path)
        text = result.get('text', '').strip()
        if text:
            return text
    except Exception as e:
        print('[transcribe] whisper not available or failed:', e)

    # 3) SpeechRecognition with Google Web Speech API (requires internet) as a fallback
    try:
        import speech_recognition as sr
        print('[transcribe] using SpeechRecognition.Google as fallback')
        # Convert to WAV using ffmpeg if necessary
        wav_path = None
        if not path.lower().endswith('.wav'):
            fd, wav_path = tempfile.mkstemp(suffix='.wav')
            os.close(fd)
            cmd = ['ffmpeg', '-y', '-i', path, wav_path]
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            wav_path = path

        r = sr.Recognizer()
        with sr.AudioFile(wav_path) as source:
            audio = r.record(source)
        text = r.recognize_google(audio)
        # cleanup temporary wav
        if wav_path and wav_path != path:
            try: os.remove(wav_path)
            except Exception: pass
        return text
    except Exception as e:
        print('[transcribe] SpeechRecognition fallback failed:', e)
        try:
            traceback.print_exc()
        except Exception:
            pass

    return None

@app.route('/')
@login_required
def new_chat():
    # ... (code for new_chat route is the same)
    conversations = Conversation.query.filter_by(author=current_user).order_by(Conversation.id.desc()).all()
    return render_template('chat.html', conversations=conversations, current_conv=None)

@app.route('/conversation/<int:conv_id>', methods=['GET', 'POST'])
@login_required
def conversation(conv_id):
    # ... (code for conversation route is the same)
    conversations = Conversation.query.filter_by(author=current_user).order_by(Conversation.id.desc()).all()
    current_conv = Conversation.query.get_or_404(conv_id)
    if current_conv.author != current_user:
        flash('You are not authorized to view this conversation.', 'danger')
        return redirect(url_for('new_chat'))
    if request.method == 'POST':
        # Check for a file upload first
        uploaded_file = request.files.get('file')
        user_prompt = request.form.get('prompt', '')
        if uploaded_file and uploaded_file.filename:
            # Save file to uploads and extract text
            filename = secure_filename(uploaded_file.filename)
            save_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
            os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
            uploaded_file.save(save_path)
            print(f"[upload] saved file to {save_path} size={os.path.getsize(save_path)}")
            try:
                extracted_text = extract_text_from_file(save_path)
                user_prompt = extracted_text or user_prompt
            except Exception as e:
                flash(f'Failed to extract text from uploaded file: {e}', 'danger')

        if user_prompt:
            istvon_json, status = generate_istvon_json(user_prompt)
            new_prompt = PromptLog(original_prompt=user_prompt, istvon_json=json.dumps(istvon_json, indent=4), status=status, conversation_id=current_conv.id, user_id=current_user.id)
            db.session.add(new_prompt)
            db.session.commit()
        return redirect(url_for('conversation', conv_id=current_conv.id))
    return render_template('chat.html', conversations=conversations, current_conv=current_conv)

@app.route('/start_new', methods=['POST'])
@login_required
def start_new():
    # ... (code for start_new route is the same)
    user_prompt = request.form.get('prompt', '')
    uploaded_file = request.files.get('file')
    if uploaded_file and uploaded_file.filename:
        filename = secure_filename(uploaded_file.filename)
        save_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
        uploaded_file.save(save_path)
        print(f"[start_new upload] saved file to {save_path} size={os.path.getsize(save_path)}")
        try:
            extracted_text = extract_text_from_file(save_path)
            user_prompt = extracted_text or user_prompt
        except Exception as e:
            flash(f'Failed to extract text from uploaded file: {e}', 'danger')

    if user_prompt:
        istvon_json, status = generate_istvon_json(user_prompt)
        new_conv = Conversation(title=user_prompt[:50], author=current_user)
        db.session.add(new_conv)
        db.session.commit()
        new_prompt = PromptLog(original_prompt=user_prompt, istvon_json=json.dumps(istvon_json, indent=4), status=status, conversation_id=new_conv.id, user_id=current_user.id)
        db.session.add(new_prompt)
        db.session.commit()
        return redirect(url_for('conversation', conv_id=new_conv.id))
    return redirect(url_for('new_chat'))


def extract_text_from_file(path):
    """Extract text from image, PDF, DOCX or TXT files.
    Returns a string with extracted text or empty string.
    """
    lower = path.lower()
    if lower.endswith('.pdf'):
        text = []
        doc = fitz.open(path)
        for page in doc:
            text.append(page.get_text())
        return '\n'.join(text)
    elif lower.endswith('.docx'):
        doc = docx.Document(path)
        return '\n'.join(p.text for p in doc.paragraphs)
    elif lower.endswith('.txt'):
        with open(path, 'r', encoding='utf-8', errors='ignore') as f:
            return f.read()
    else:
        # Try image OCR
        try:
            img = Image.open(path)
            return pytesseract.image_to_string(img)
        except Exception:
            return ''

# --- ISTVON Generation Logic (No changes here) ---
def generate_istvon_json(user_prompt):
    # Build a clear system prompt instructing the model to return a JSON object
    system_prompt = (
        "Your task is to act as a prompt analyzer and return a JSON object with the exact keys: "
        "Instructions, Source Data, Tools, Variable, Outcome, Notification. "
        "Respond ONLY with a valid JSON object and nothing else."
    )
    ollama_api_url = "http://localhost:11434/api/generate"
    payload = {"model": "llama3", "system": system_prompt, "prompt": user_prompt, "format": "json", "stream": False}

    try:
        response = requests.post(ollama_api_url, json=payload, timeout=60)
        response.raise_for_status()
        # Ollama returns a JSON object where the model output is in the 'response' field
        response_text = response.json().get('response', '')

        # Try to load the model's response as JSON. If that fails, try to recover.
        try:
            istvon_data = json.loads(response_text)
        except Exception:
            # If the response isn't strict JSON, attempt to extract a JSON substring
            istvon_data = {}
            try:
                start = response_text.find('{')
                end = response_text.rfind('}')
                if start != -1 and end != -1 and end > start:
                    istvon_data = json.loads(response_text[start:end+1])
            except Exception:
                istvon_data = {}

        keys = ["Instructions", "Source Data", "Tools", "Variable", "Outcome", "Notification"]
        final_data = {}
        for key in keys:
            val = istvon_data.get(key) if isinstance(istvon_data, dict) else None
            # Normalize None to empty string
            if val is None:
                final_data[key] = ""
            elif isinstance(val, list):
                # Join simple lists into a comma-separated string; for complex items, pretty-print JSON
                if all(isinstance(i, (str, int, float)) for i in val):
                    final_data[key] = ', '.join(str(i) for i in val)
                else:
                    final_data[key] = json.dumps(val, indent=2)
            elif isinstance(val, dict):
                final_data[key] = json.dumps(val, indent=2)
            else:
                # Coerce to str and strip whitespace
                final_data[key] = str(val).strip()

        # If all fields are empty, log the raw response for troubleshooting and try a fallback
        if all(not v for v in final_data.values()):
            print("[generate_istvon_json] empty result — raw model response:\n", response_text)
            # As a fallback, put the whole response into Instructions so the UI shows something
            final_data['Instructions'] = response_text.strip()

        return final_data, "Success"
    except Exception as e:
        print(f"Error communicating with Ollama: {e}")
        return {"error": str(e)}, "Failure"

# --- Main execution block ---
if __name__ == '__main__':
    # We no longer create the DB here
    app.run(debug=True)