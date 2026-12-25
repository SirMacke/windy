import os
import sys
import time
import argparse
import logging
import signal
from multiprocessing import Event, Process

from config import DB_PATH, COLLECTION_INTERVAL, USE_API_SUBMISSION, API_URL
from db.init import initialize_db
from collector import SensorCollector
import api

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger('windy')

def start_collector(interval):
    """Start the data collector process"""
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    collector = SensorCollector(DB_PATH, interval, USE_API_SUBMISSION, API_URL)
    collector.start_collection()

def start_api_server(listening):
    """Start the Flask API server and set the event once it listens"""
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    api.run_server(on_listening=listening.set)

def main():
    """Main entry point for the weather telemetry system"""
    parser = argparse.ArgumentParser(description='Windy Weather Telemetry System')
    parser.add_argument('--api-only', action='store_true', help='Run only the API server')
    parser.add_argument('--collector-only', action='store_true', help='Run only the data collector')
    parser.add_argument('--interval', type=int, default=COLLECTION_INTERVAL, 
                        help=f'Data collection interval in seconds (default: {COLLECTION_INTERVAL})')
    args = parser.parse_args()

    # Initialize the database
    try:
        initialize_db(DB_PATH)
        logger.info(f"Database initialized at {DB_PATH}")
    except Exception as e:
        logger.error(f"Failed to initialize database: {e}")
        return 1

    # Determine what components to run
    run_api = not args.collector_only
    run_collector = not args.api_only

    processes = []
    listening = Event()

    # Stop the processes below as well when this one is told to stop
    signal.signal(signal.SIGTERM, lambda signum, frame: sys.exit(0))

    try:
        # Start the API server if requested
        if run_api:
            logger.info("Starting API server...")
            api_process = Process(name="API server", target=start_api_server, args=(listening,))
            api_process.start()
            processes.append(api_process)
            # The collector reads the sensors as soon as it starts. Without this wait, every
            # restart by systemd would save an extra reading while the port is taken.
            while api_process.is_alive() and not listening.wait(0.2):
                pass

        # Start the collector if requested
        if run_collector and (not run_api or listening.is_set()):
            logger.info(f"Starting data collector with interval {args.interval}s...")
            collector_process = Process(name="data collector", target=start_collector, args=(args.interval,))
            collector_process.start()
            processes.append(collector_process)

        # Keep running while every process does. If one stops, exit with an error
        # so that systemd restarts the service.
        while all(p.is_alive() for p in processes):
            time.sleep(1)

        for p in processes:
            if not p.is_alive():
                logger.error(f"The {p.name} stopped unexpectedly (exit code {p.exitcode})")
        return 1

    except KeyboardInterrupt:
        logger.info("Shutting down...")
    finally:
        # Terminate all processes
        for p in processes:
            if p.is_alive():
                p.terminate()
                p.join()

    return 0

if __name__ == "__main__":
    sys.exit(main())
