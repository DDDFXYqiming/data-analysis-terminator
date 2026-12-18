from difflib import SequenceMatcher
from math import nextafter
from random import Random

from terminator.analysis.metrics.standalone.duplicate_groups import _cluster_candidates


def _old_clusters(items, threshold):
    clusters = []
    for item in items:
        placed = False
        for cluster in clusters:
            if item[0] == cluster[0][0]:
                break
            matcher = SequenceMatcher(None, item[0], cluster[0][0])
            if matcher.quick_ratio() < threshold:
                continue
            if matcher.ratio() >= threshold:
                cluster.append(item)
                placed = True
                break
        if not placed:
            clusters.append([item])
    return clusters


def test_matches_original_order_at_exact_bounds_with_unicode_and_autojunk():
    cases = [
        ["tide", "diet", "diet", "tide", "side", "time", ""],
        ["ABCDEFGHI", "ABCDEFGHIa", "bc", "", ""],
        ["重复内容"+"城"*222, "重复内容"+"城"*210+"临港", "城"*211+"重复内容", "临港"*150],
        ["ru", "合同甲", "甲合同", "合同乙", "合同", "甲合同", "合同甲", "😀混合", "😀混甲"],
    ]
    for words in cases:
        for reverse in (False, True):
            words = words[::-1] if reverse else words
            items = [[text, str(i)] for i,text in enumerate(words)]
            for threshold in (
                0, .1, .25, .5, nextafter(.5, 0), nextafter(.5, 1), nextafter(.9, 0), .9, nextafter(.9, 1), 1, 1.01
            ):
                assert _cluster_candidates(items, threshold) == _old_clusters(items, threshold)


def test_more_than_64_cluster_heads_match_legacy_exactly():
    rng = Random(568)
    words = [''.join(rng.choices("丙甲乙丁戊己办理退款", k=83)) for _ in range(78)]
    words += [w + "附" for w in words[61:73]]
    items = [[text, str(i)] for i,text in enumerate(words)]
    assert _cluster_candidates(items, .9) == _old_clusters(items, .9)


def test_character_bound_matches_quick_ratio_on_both_sides_of_cutoff():
    from collections import Counter

    from terminator.analysis.metrics.standalone.duplicate_groups import _can_reach_threshold

    rng = Random(623)
    for _ in range(400):
        left, right = ("".join(rng.choices("标签0123😀关键词", k=rng.randrange(1, 110))) for _ in range(2))
        bound = SequenceMatcher(None, left, right).quick_ratio()
        length, total = len(left), len(left) + len(right)
        for threshold in (bound, nextafter(bound, 1.1), nextafter(bound, 0), 0.9):
            possible = 2.0 * min(length, len(right)) / total >= threshold and _can_reach_threshold(
                Counter(left), Counter(right), length, total, threshold
            )
            assert possible == (bound >= threshold)
