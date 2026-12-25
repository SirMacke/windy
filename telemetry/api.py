from flask import Flask, request, jsonify
import sqlite3
import math
import os
from datetime import datetime, timezone
from functools import wraps

from config import DB_PATH, API_KEY, REQUIRE_API_KEY
from db.init import get_db_connection
from db.data import get_latest_readings, get_readings_by_timerange, save_sensor_reading

app = Flask(__name__)

# Most readings one request for the latest readings can return
MAX_LIMIT = 50000

# Helper function for database connection
def get_db():
    conn = get_db_connection(DB_PATH)
    conn.row_factory = sqlite3.Row  # This enables column access by name
    return conn

# Decorator to handle database connections
def with_db_connection(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        conn = get_db()
        try:
            result = f(conn, *args, **kwargs)
            return result
        finally:
            conn.close()
    return decorated_function

# Decorator to require API key for protected endpoints
def require_api_key(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not REQUIRE_API_KEY:
            return f(*args, **kwargs)
            
        # Check for API key in header or query parameters
        api_key = request.headers.get('X-API-Key') or request.args.get('api_key')
        
        if not api_key or api_key != API_KEY:
            return jsonify({
                "error": "Unauthorized. Valid API key required."
            }), 401
            
        return f(*args, **kwargs)
    return decorated_function

def parse_time(value):
    """Convert an ISO 8601 time to the format SQLite stores: UTC, with a space before the time"""
    # Python 3.10 does not accept the "Z" that JavaScript's toISOString() ends with
    if value.endswith(('Z', 'z')):
        value = value[:-1] + '+00:00'
    time = datetime.fromisoformat(value)
    if time.tzinfo is not None:
        time = time.astimezone(timezone.utc).replace(tzinfo=None)
    return time.isoformat(sep=' ')

def parse_number(value):
    """Convert a measured value to a float. Raises an error for anything but a finite number"""
    if isinstance(value, bool):
        raise TypeError("not a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("not a finite number")
    return number

@app.route('/api/readings/latest', methods=['GET'])
@with_db_connection
def latest_readings(conn):
    """Get the latest sensor readings"""
    sensor_type = request.args.get('sensor_type')
    
    try:
        limit = int(request.args.get('limit', 10))
    except ValueError:
        limit = 0
    if not 1 <= limit <= MAX_LIMIT:
        return jsonify({"error": f"limit must be a whole number from 1 to {MAX_LIMIT}"}), 400
    
    readings = get_latest_readings(conn, limit, sensor_type)
    return jsonify(readings)

@app.route('/api/readings/range', methods=['GET'])
@with_db_connection
def readings_by_range(conn):
    """Get readings within a date range"""
    start_time = request.args.get('start', type=str)
    end_time = request.args.get('end', type=str)
    sensor_type = request.args.get('sensor_type')
    
    if not start_time or not end_time:
        return jsonify({"error": "start and end parameters are required"}), 400
    
    try:
        start_time = parse_time(start_time)
        end_time = parse_time(end_time)
    except (ValueError, OverflowError):
        return jsonify({
            "error": "start and end must be ISO 8601 times, such as 2023-04-06T12:00:00Z "
                     "or 2023-04-06T14:00:00%2B02:00 (write + as %2B in a URL)"
        }), 400
    
    readings = get_readings_by_timerange(conn, start_time, end_time, sensor_type)
    return jsonify(readings)

def is_text(value):
    """Whether a value is text that the database can store"""
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        value.encode()
        return True
    except UnicodeEncodeError:
        return False

@app.route('/api/readings/submit', methods=['POST'])
@require_api_key
@with_db_connection
def submit_reading(conn):
    """Submit a new sensor reading (protected with API key)"""
    data = request.get_json(silent=True)
    
    if not isinstance(data, dict):
        return jsonify({"error": "The body must be a JSON object, sent as application/json"}), 400
    
    sensor_type = data.pop('sensor_type', None)
    if not is_text(sensor_type):
        return jsonify({"error": "sensor_type is required and must be text"}), 400
    
    for field in ('temperature', 'humidity', 'wind_speed', 'wind_direction'):
        value = data.get(field)
        # The wind direction is stored as text, so a name such as "NW" is fine
        if value is None or (field == 'wind_direction' and is_text(value)):
            continue
        try:
            data[field] = parse_number(value)
        except (TypeError, ValueError, OverflowError):
            return jsonify({"error": f"{field} must be a number"}), 400
    
    # Save the reading to the database
    reading_id = save_sensor_reading(conn, sensor_type, data)
    
    return jsonify({
        "success": True,
        "reading_id": reading_id
    })

@app.route('/api/sensors', methods=['GET'])
@with_db_connection
def list_sensors(conn):
    """List all registered sensors"""
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM sensors WHERE active = 1')
    
    # Get column names
    columns = [description[0] for description in cursor.description]
    
    # Return results as list of dictionaries
    results = []
    for row in cursor.fetchall():
        results.append(dict(zip(columns, row)))
    
    return jsonify(results)

@app.route('/api/health', methods=['GET'])
def health_check():
    """Basic health check endpoint"""
    return jsonify({
        "status": "healthy",
        "timestamp": datetime.now(timezone.utc).isoformat()
    })

if __name__ == "__main__":
    app.run(debug=True, host='0.0.0.0', port=5000) 