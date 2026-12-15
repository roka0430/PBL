import os
import time
from functools import wraps

from werkzeug.security import check_password_hash
from flask import (
    Flask,
    jsonify,
    abort,
    render_template,
    request,
    Response,
    redirect,
    url_for,
    send_from_directory,
)
from flask_login import (
    LoginManager,
    UserMixin,
    login_user,
    logout_user,
    current_user,
    login_required,
)

from .enums import WateringResult


class User(UserMixin):
    def __init__(self, user_id: str, role: str):
        self.id = user_id
        self.role = role


# ---------- 環境変数 ----------
SECRET_KEY = os.environ["SECRET_KEY"]
ADMIN_PASSWORD_HASH = os.environ["ADMIN_PASSWORD_HASH"]
VIEWER_PASSWORD_HASH = os.environ["VIEWER_PASSWORD_HASH"]

# ---------- Flask ----------
app = Flask(__name__, template_folder="../templates", static_folder="../static")
app.secret_key = SECRET_KEY

# ---------- Flask-Login ----------
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = "login_get"


# ==================================================
# キャッシュ制御
# ==================================================


@app.after_request
def add_no_cache(response):
    if request.path.startswith("/static/"):
        response.headers["Cache-Control"] = "public, max-age=3600"
    else:
        response.headers["Cache-Control"] = "no-store"

    return response


# ==================================================
# 管理者権限
# ==================================================


def admin_required(func):
    @wraps(func)
    @login_required
    def wrapper(*args, **kwargs):
        if getattr(current_user, "role", None) != "admin":
            return redirect(url_for("home"))

        return func(*args, **kwargs)

    return wrapper


def admin_api_required(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            abort(401)

        if getattr(current_user, "role", None) != "admin":
            abort(403)

        return func(*args, **kwargs)

    return wrapper


# ==================================================
# ログイン・ログアウト処理
# ==================================================


@login_manager.user_loader
def load_user(user_id: str) -> User | None:
    if user_id == "admin":
        return User("admin", "admin")

    if user_id == "viewer":
        return User("viewer", "viewer")

    return None


@app.post("/login")
def login_post():
    if current_user.is_authenticated:
        return redirect(url_for("home"))

    role = request.form["role"]
    password = request.form["password"]

    if role == "admin":
        if check_password_hash(ADMIN_PASSWORD_HASH, password):
            login_user(User("admin", "admin"))
            return redirect(url_for("home"))

    elif role == "viewer":
        if check_password_hash(VIEWER_PASSWORD_HASH, password):
            login_user(User("viewer", "viewer"))
            return redirect(url_for("home"))

    return render_template("login.html", error="パスワードが正しくありません")


@app.post("/logout")
def logout():
    logout_user()
    return redirect(url_for("login_get"))


# ==================================================
# ページ表示
# ==================================================


@app.get("/")
@login_required
def home():
    return render_template(
        "index.html", page_class="page-home", cache_buster=time.time()
    )


@app.get("/login")
def login_get():
    if current_user.is_authenticated:
        return redirect(url_for("home"))

    return render_template(
        "login.html", page_class="page-login", cache_buster=time.time()
    )


@app.get("/admin")
@admin_required
def admin():
    return render_template(
        "admin.html", page_class="page-admin", cache_buster=time.time()
    )


# ==================================================
# API
# ==================================================


@app.get("/favicon.ico")
def get_favicon():
    return send_from_directory(
        app.static_folder, "images/favicon.png", mimetype="image/png"
    )


@app.get("/api/health")
@login_required
def get_health():
    return {"status": "ok"}


@app.get("/api/status")
@login_required
def get_status():
    return {"status": app.system.get_status().value}


@app.get("/api/settings")
@login_required
def get_settings():
    return jsonify(app.system.get_settings())


@app.get("/api/settings/definition")
@login_required
def get_setting_definitions():
    return jsonify(app.system.get_setting_definitions())


@app.post("/api/settings")
@admin_required
def post_setting():
    data = request.get_json()
    key = data.get("key")
    value = data.get("value")

    result = app.system.set_setting(key, value)

    if not result["success"]:
        return jsonify(result), 400

    return jsonify(result), 200


@app.get("/api/watering-history")
@login_required
def get_watering_history():
    before_id = request.args.get("before_id", default=None, type=int)
    before_id = None if before_id == None else max(1, before_id)

    after_id = request.args.get("after_id", default=None, type=int)
    after_id = None if after_id == None else max(1, after_id)

    limit = request.args.get("limit", default=10, type=int)
    limit = max(1, min(limit, 100))

    histories = app.system.get_watering_history(before_id, after_id, limit)

    for history in histories:
        history["watering_type"] = history["watering_type"].value

    return jsonify(
        {
            "histories": histories,
            "total_count": app.system.get_history_count(),
        }
    )


@app.get("/api/sensor-history")
@login_required
def get_sensor_history():
    limit = 10
    histories = app.system.get_sensor_history(limit)

    return jsonify(histories)


@app.get("/api/sensors")
@login_required
def get_sensor_values():
    values = app.system.get_sensor_values()
    values_dict = values.to_dict()

    if values_dict["temperature"] is not None:
        values_dict["temperature"]["alert"] = app.system.get_temperature_alert()

    return values_dict


@app.get("/api/temperature-alert")
@login_required
def get_temperature_alert():
    return app.system.get_temperature_alert()


@app.get("/api/image")
@login_required
def get_image():
    image = app.system.get_image()

    response = Response(image.data, mimetype="image/jpeg")
    response.headers["MizuMori-Captured-At"] = image.captured_at.isoformat()

    return response


@app.get("/api/stream")
@login_required
def get_stream():
    response = Response(
        app.system.get_mjpeg_frames(),
        mimetype="multipart/x-mixed-replace; boundary=frame",
    )
    response.headers["X-Accel-Buffering"] = "no"

    return response


@app.post("/api/watering")
@admin_api_required
def watering():
    amount_ml = request.form["amount"]
    result = app.system.manual_watering(amount_ml)

    if result == WateringResult.ACCEPTED:
        return jsonify({"success": True}), 202
    else:
        return jsonify({"success": False, "error": result.value}), 400


@app.post("/api/watering/stop")
@admin_api_required
def stop_watering():
    app.system.stop_watering()
    return {"status": "accepted"}


@app.post("/api/watering/emergency-stop")
@admin_api_required
def emergency_stop():
    app.system.emergency_stop()
    return {"status": "accepted"}


@app.get("/api/auto-watering-mode")
@login_required
def get_auto_watering_mode():
    mode = app.system.get_auto_watering_mode()
    return jsonify({"mode": mode})


@app.post("/api/auto-watering-mode")
@admin_api_required
def post_auto_watering_mode():
    data = request.get_json()
    mode = data.get("mode")

    app.system.set_auto_watering_mode(mode)
    return {"status": "accepted"}


@app.post("/api/calibration/soil-moisture-dry")
@admin_api_required
def post_calibrate_soil_moisture_dry():
    key = "sys.soil_moisture_dry"

    try:
        value = app.system.calibrate(key)
        return jsonify({"status": "success", "key": key, "value": value}), 200
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@app.post("/api/calibration/soil-moisture-wet")
@admin_api_required
def post_calibrate_soil_moisture_wet():
    key = "sys.soil_moisture_wet"

    try:
        value = app.system.calibrate(key)
        return jsonify({"status": "success", "key": key, "value": value}), 200
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@app.post("/api/calibration/pump-flow-rate")
@admin_api_required
def post_calibrate_pump_flow_rate():
    key = "sys.pump_flow_rate_ml_sec"
    data = request.get_json()
    duration_sec = float(data.get("duration_sec"))

    try:
        app.system.calibrate(key, {"duration_sec": duration_sec})
        return jsonify({"status": "success", "key": key}), 200
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


# ==================================================
# 起動
# ==================================================


def run_server(system, host, port):
    app.system = system
    app.run(host=host, port=port, debug=False, use_reloader=False, threaded=True)
