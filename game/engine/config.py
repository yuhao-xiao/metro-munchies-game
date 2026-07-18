"""Global constants. Tune values here, not scattered across call sites."""

SCREEN_W = 800
SCREEN_H = 600
FPS = 60
TICK_RATE = 1 / 60  # fixed logic timestep, seconds

BG_COLOR = (20, 24, 36)

GRAVITY = 1400.0       # px/s^2
TERMINAL_VELOCITY = 1200.0  # px/s

PLAYER_MOVE_SPEED = 220.0  # px/s
PLAYER_JUMP_SPEED = 520.0  # px/s, applied upward (negative dy)
