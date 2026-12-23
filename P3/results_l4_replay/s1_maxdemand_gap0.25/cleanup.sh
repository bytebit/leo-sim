#!/usr/bin/env bash
set -euo pipefail
ip netns del leo_n0 2>/dev/null || true
ip netns del leo_n1 2>/dev/null || true
ip netns del leo_n2 2>/dev/null || true
ip netns del leo_n3 2>/dev/null || true
ip netns del leo_n4 2>/dev/null || true
ip netns del leo_n5 2>/dev/null || true
ip netns del leo_n6 2>/dev/null || true
ip netns del leo_n7 2>/dev/null || true
