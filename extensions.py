from flask_socketio import SocketIO

# threading mode: works with the stock Werkzeug server + simple-websocket, and
# plays nicely with TensorFlow (no green-thread monkey patching).
socketio = SocketIO(async_mode="threading")
