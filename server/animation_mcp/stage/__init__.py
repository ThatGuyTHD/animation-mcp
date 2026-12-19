"""The stage: animation written as a timing chart of poses and played on a puppet.

words.py   the pose vocabulary (arms, legs, body, head by name)
sheet.py   the clip as written: poses with frame counts, checked and laid out in time
model.py   the puppet: one frame of body controls put onto a measured R6 or R15 rig
motion.py  the performance: every frame between the poses, follow-through, effects
fx.py      effects and expressions layered on the performance
draw.py    pictures of it
notes.py   what a director would say about it
ideas.py   different ways to stage a move, and whether a clip repeats an earlier one
tools.py   the tools an AI calls

Vectors an author writes are [right, up, forward] in studs; angles are degrees. Inside, positions are
Roblox axes (+X right, +Y up, -Z forward) with y = 0 on the floor.
"""
