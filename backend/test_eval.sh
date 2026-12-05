#!/bin/bash
# Test OfferPilot Eval Harness

cd "$(dirname "$0")"

echo "=== OfferPilot Eval Harness Test ==="
echo ""

echo "1. Schema version check:"
python -m evals --schema
echo ""

echo "2. Run evaluation on default corpus:"
python -m evals --corpus evals/corpus/v0.3.0-alpha.1.json
EXIT_CODE=$?
echo ""

echo "Exit code: $EXIT_CODE"
if [ $EXIT_CODE -eq 0 ]; then
    echo "✅ All thresholds passed"
elif [ $EXIT_CODE -eq 1 ]; then
    echo "⚠️  Corpus valid, but quality thresholds failed"
elif [ $EXIT_CODE -eq 2 ]; then
    echo "❌ Validation failed"
fi

echo ""
echo "3. Pretty-print report:"
python -m evals --corpus evals/corpus/v0.3.0-alpha.1.json --pretty | head -30
