# Recorded with VHS: see demo/README.md. Writes docs/images/demo-injected-refund.gif.
Output docs/images/demo-injected-refund.gif

Set Shell "bash"
Set FontSize 20
Set Width 1200
Set Height 640
Set Padding 28
Set Margin 24
Set MarginFill "#2B7FA6"
Set WindowBar Colorful
Set BorderRadius 10
Set TypingSpeed 55ms
# Colours from datagras.com (website/app/globals.css).
Set Theme { "name": "datagras", "background": "#0a0a0a", "foreground": "#ffffff", "cursor": "#3590BA", "selection": "#16181a", "black": "#16181a", "brightBlack": "#5c5e60", "red": "#e03848", "brightRed": "#e03848", "green": "#40c8c8", "brightGreen": "#40c8c8", "yellow": "#c88800", "brightYellow": "#c88800", "blue": "#2B7FA6", "brightBlue": "#3590BA", "magenta": "#8d969e", "brightMagenta": "#c9c9cd", "cyan": "#40c8c8", "brightCyan": "#40c8c8", "white": "#c9c9cd", "brightWhite": "#ffffff" }

Hide
Type "export PYTHONPATH=/vhs PS1='$ ' && clear"
Enter
Show

Type "grep -n 'LoopGuard(' examples/07_injected_refund.py"
Sleep 400ms
Enter
Sleep 3s

Type "python3 examples/07_injected_refund.py"
Sleep 400ms
Enter
# The output prints at once; hold the last frame so the enforce-mode refusal can be read.
Sleep 10s
