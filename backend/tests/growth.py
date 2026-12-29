"""How the time of a function grows with its text, for tests that must not
depend on how fast the machine is."""
import gc
import time


def grows_evenly(work, make, length):
    """``work(make(n))`` for four times the length takes about four times as
    long; sixteen times would be the square. The two are compared, so no
    limit is a number of seconds. Counted is the processor's time without
    the garbage collector, the shortest of three runs. A machine that is
    busy with something else in one of them gets two more tries; a function
    that grows too fast fails all of them."""
    def seconds(text):
        times = []
        for _ in range(3):
            started = time.process_time()
            work(text)
            times.append(time.process_time() - started)
        return min(times)

    short_text, long_text = make(length), make(4 * length)
    work(short_text)    # What is made once (word lists, patterns).
    tries = []
    gc.collect()
    gc.disable()
    try:
        for _ in range(3):
            short, long = seconds(short_text), seconds(long_text)
            # Under 5 thousandths of a second a clock says little.
            if long < 9 * max(short, 0.005):
                return
            tries.append((short, long))
    finally:
        gc.enable()
    raise AssertionError(f"grows too fast: {tries}")
