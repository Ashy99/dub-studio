"""Give players time on either side of an automatically timed line."""


def player_window(start, end, lower, upper):
    return round(max(lower, start - 0.5), 3), round(min(upper, end + 0.5), 3)
