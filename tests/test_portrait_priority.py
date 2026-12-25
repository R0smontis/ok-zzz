from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np
import pytest

from onedragon.base.matcher.template_matcher import TemplateMatcher
from zzz_od.auto_battle import portrait_search
from zzz_od.auto_battle.auto_battle_context import AutoBattleContext
from zzz_od.auto_battle.auto_battle_agent_context import TeamInfo
from zzz_od.game_data.agent import AgentEnum


def test_partial_party_reuses_observed_skin_before_scanning_full_catalogue(ctx):
    agent = AgentEnum.ROXY.value
    context = AutoBattleContext(ctx).agent_context
    context.team_info = TeamInfo(['洛克茜', None, None])
    context.team_info.agent_list[0].matched_template_id = 'roxy'
    candidates = context.get_possible_agent_list()
    image = cv2.cvtColor(cv2.imread('assets/template/battle/avatar_1_roxy/raw.png'), cv2.COLOR_BGR2RGB)
    with patch.object(ctx.tm, 'match_template', wraps=ctx.tm.match_template) as matcher:
        assert context._match_agent_in(image, True, candidates) == (agent, 'roxy')
    assert matcher.call_count == 1
    assert len(candidates) == len(AgentEnum)


def test_portrait_history_keeps_missing_backup_candidate_and_clears_next_battle(ctx):
    context = AutoBattleContext(ctx).agent_context
    agent = AgentEnum.ROXY.value
    context._known_portrait_templates[agent.agent_id] = (agent, 'roxy')
    context.team_info = TeamInfo(['克拉蕾', None, None])
    assert (agent, 'roxy') in context.get_possible_agent_list()
    context.init_battle_agent_context()
    assert (agent, 'roxy') not in context.get_possible_agent_list()
    assert (agent, None) in context.get_possible_agent_list()


def test_unmatched_new_portrait_still_reaches_full_catalogue(ctx):
    context = AutoBattleContext(ctx).agent_context
    context.team_info = TeamInfo(['克拉蕾', None, None])
    context.team_info.agent_list[0].matched_template_id = 'claret'
    image = cv2.cvtColor(cv2.imread('assets/template/battle/avatar_1_roxy/raw.png'), cv2.COLOR_BGR2RGB)
    assert context._match_agent_in(image, True, context.get_possible_agent_list())[0] == AgentEnum.ROXY.value


def _context_for_templates(templates):
    loader = SimpleNamespace(get_template=lambda _, name: templates.get(name))
    return SimpleNamespace(template_loader=loader, tm=TemplateMatcher(loader))


def _template(raw, mask):
    return SimpleNamespace(raw=raw, mask=mask, get_image=lambda _: raw)


@pytest.mark.parametrize('alpha', [.55, .59])
@pytest.mark.parametrize('candidates,shared', [(65, False), (3, True)])
def test_near_threshold_portrait_uses_original_score_and_location(alpha, candidates, shared):
    rng = np.random.default_rng(15)
    raw = rng.integers(0, 256, (76, 76, 3), np.uint8)
    mask = cv2.circle(np.zeros(raw.shape[:2], np.uint8), (38, 38), 37, 255, -1)
    source = rng.integers(0, 256, (96, 96, 3), np.uint8)
    patch_img = source[20:, 20:]
    patch_img[:] = cv2.addWeighted(raw, alpha, patch_img, 1 - alpha, 0)
    ctx = _context_for_templates({'skin': _template(raw, mask)})
    reference = ctx.tm.match_template(source, 'battle', 'skin', threshold=.8).max
    with patch.object(ctx.tm, 'match_template', wraps=ctx.tm.match_template) as matcher:
        actual = portrait_search.PortraitSearch(ctx, source, candidates, shared_mask=shared).match('skin')
        matcher.assert_called_once()
    if alpha == .55:
        assert actual is reference is None
    else:
        assert actual.confidence == reference.confidence
        assert (actual.x, actual.y) == (reference.x, reference.y) == (20, 20)


@pytest.mark.parametrize('candidates,shared', [(65, False), (3, True)])
def test_portrait_norms_are_shared_only_with_identical_masks_in_one_crop(candidates, shared):
    rng = np.random.default_rng(923)
    image = rng.integers(0, 256, (70, 90, 3), np.uint8)
    raw = image[5:55, 10:80].copy()
    mask = np.full(raw.shape[:2], 255, np.uint8)
    ctx = _context_for_templates({'wrong': _template(255 - raw, mask.copy()),
                                  'correct': _template(raw, mask),
                                  'other': _template(raw, np.triu(mask))})
    with patch.object(portrait_search, '_window_norms', wraps=portrait_search._window_norms) as norms, \
            patch.object(ctx.tm, 'match_template', wraps=ctx.tm.match_template) as matcher:
        search = portrait_search.PortraitSearch(ctx, image, candidates, shared_mask=shared)
        assert search.match('wrong') is None
        matcher.assert_not_called()
        assert search.match('correct') is not None
        assert norms.call_count == 1
        assert search.match('other') is not None
        assert norms.call_count == 2
        assert portrait_search.PortraitSearch(ctx, 255 - image, candidates, shared_mask=shared).match('wrong') is not None
        assert norms.call_count == 3


def test_low_contrast_and_small_rosters_keep_original_matcher():
    rng = np.random.default_rng(11)
    image = rng.integers(0, 256, (60, 100, 3), np.uint8)
    raw = image[:40, :70].copy()
    mask = np.full(raw.shape[:2], 255, np.uint8)
    ctx = _context_for_templates({'skin': _template(raw, mask),
                                  'flat': _template(np.zeros_like(raw), mask),
                                  'unmasked': _template(raw, None)})
    with patch.object(ctx.tm, 'match_template', wraps=ctx.tm.match_template) as matcher:
        portrait_search.PortraitSearch(ctx, np.zeros_like(image), 65).match('skin')
        portrait_search.PortraitSearch(ctx, image, 65).match('flat')
        portrait_search.PortraitSearch(ctx, image, 65).match('unmasked')
        portrait_search.PortraitSearch(ctx, 255 - image, 3).match('skin')
        portrait_search.PortraitSearch(ctx, 255 - image, 2, shared_mask=True).match('skin')
        portrait_search.PortraitSearch(ctx, np.zeros_like(image), 3, shared_mask=True).match('skin')
        assert matcher.call_count == 6
