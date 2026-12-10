# Recording the demo GIF

`injected-refund.tape` records `examples/07_injected_refund.py` with
[VHS](https://github.com/charmbracelet/vhs). The output is a real run, not a mock-up.

From the repository root:

```bash
docker build -t loop-guard-demo demo
docker run --rm -v "$PWD:/vhs" loop-guard-demo demo/injected-refund.tape
```

This writes `docs/images/demo-injected-refund.gif`. Re-record it whenever the example's output changes.
