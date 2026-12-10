# Recorded with VHS: see demo/README.md. Writes docs/images/demo-injected-refund.gif.
Output docs/images/demo-injected-refund.gif

Set Shell "bash"
Set FontSize 18
Set Width 1280
Set Height 600
Set Padding 24
Set TypingSpeed 35ms

Hide
Type "export PYTHONPATH=/vhs PS1='$ ' && clear"
Enter
Show

Type "grep -n 'LoopGuard(' examples/07_injected_refund.py"
Enter
Sleep 2.5s

Type "python3 examples/07_injected_refund.py"
Enter
Sleep 9s
