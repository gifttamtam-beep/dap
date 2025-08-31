from flask import Flask

app = Flask(__name__)

@app.route("/")
def index():
    return "HELLO, FLASK IS RUNNING ON HAWKHOST!"

# TIDAK PERLU if __name__ == '__main__' untuk hosting HawkHost/cPanel
