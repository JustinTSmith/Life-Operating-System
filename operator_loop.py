
import time
from datetime import datetime
from briefing import main as morning
from reflection import main as evening
from ceo.ceo_agent import run_ceo

def run():
    last_m, last_e, last_c = None, None, None

    while True:
        now = datetime.now()

        if now.hour == 8 and last_m != now.date():
            morning()
            last_m = now.date()

        if now.hour == 20 and last_e != now.date():
            evening()
            last_e = now.date()

        if now.weekday() == 6 and last_c != now.date():
            run_ceo()
            last_c = now.date()

        time.sleep(60)

if __name__ == "__main__":
    run()
