"""Historical answer normalization (02 §5). A pure, deterministic engine: no database, no network, no
model calls. The persistence wrapper lives in `sqp.history`.

Pipeline: canonicalize and split into claims → exact deduplication → assertion features (lexicon) →
clustering under hard feature constraints → conflict detection over all clusters → flags → routes.
"""
