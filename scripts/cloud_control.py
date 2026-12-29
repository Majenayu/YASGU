"""Set or clear the persistent kill switch without rendering or uploading."""
import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pipeline import budget
import export_dashboard_data

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--action", choices=("stop", "resume"), required=True)
    args = parser.parse_args()
    budget.set_kill(args.action == "stop")
    export_dashboard_data.export_all()
    print("Cloud control:", args.action)
