set -e
BRANCH_NAME=$1
ASSERT_EXAMPLES=${ASSERT_EXAMPLES:-.ci/assert_example_results.py}

flux resource list

# Install necessary dependencies
sudo apt-get update -y
sudo apt-get upgrade -y
sudo apt-get install -y python3-pip python3-venv libjson-glib-dev

# Install canary into a venv that can see the container's system Flux bindings
python3 -m venv --system-site-packages canary
source canary/bin/activate
python3 -m pip install "canary-wm@git+https://git@github.com/sandialabs/canary@$BRANCH_NAME"
canary fetch examples

# canary flux run reaches its allocation at `flux uri --remote`, an ssh:// URI, by
# running `$FLUX_SSH HOST COMMAND...` (no options: checked with flux-core 0.92).  This
# instance's brokers all run here.
printf '#!/bin/sh\nshift\nexec "$@"\n' > "$HOME/flux-ssh"
chmod +x "$HOME/flux-ssh"
export FLUX_SSH="$HOME/flux-ssh"

run_examples() {
  echo " "
  echo "------------------------ canary $* ----------------------"
  echo " "
  # Without this, a run that fails before it starts leaves the previous run's results
  # for the assertion to pass on.
  rm -rf .canary
  canary -d "$@" ./examples > canary.log 2>&1 || true
  python3 "$ASSERT_EXAMPLES" || {
    cat canary.log
    cat .canary/sessions/*/flux*/canary-out.txt || true
    exit 1
  }
}

run_examples run -b scheduler=flux:py
run_examples run -b scheduler=flux:sh -b spec=count:3,nodes:any
run_examples flux run

echo " "
echo "----------------------- Done! ----------------------"
