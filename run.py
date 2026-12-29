"""One command to run YASGU locally:  python run.py
Starts the dashboard at http://127.0.0.1:8765/?v=4 and opens it in your browser.
"""
import pathlib
import sys
import threading
import webbrowser

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
URL = "http://127.0.0.1:8765/?v=4"

if __name__ == "__main__":
    import uvicorn
    from dashboard.app import app
    threading.Timer(1.5, lambda: webbrowser.open(URL)).start()
    print("YASGU dashboard:", URL)
    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="warning")