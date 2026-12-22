import unittest,asyncio
from unittest.mock import AsyncMock,patch
import farm,learned
import numpy as np

class TestNightstandRoute(unittest.IsolatedAsyncioTestCase):
    async def test_correct_sideways_before_walking(self):
        bot=object.__new__(farm.Bot)
        img=np.zeros((804,1430,3),np.uint8)
        bot.face=AsyncMock(side_effect=[(img,None,-130,(14.2,16.7)),(img,None,-133,(13.1,18))])
        bot.call=AsyncMock()
        bot.open_safe_here=AsyncMock(return_value=True)
        with patch.object(farm.prompt,'read',side_effect=[(None,None),('large_nightstand','open')]):
            self.assertTrue(await bot.align_nightstand((13.4,17.8),-133))
        self.assertEqual(bot.call.await_count,1)
        self.assertEqual(bot.call.await_args.kwargs['keys'],'d')

    async def test_never_search_for_metal_safe(self):
        bot=object.__new__(farm.Bot)
        bot.goto_safe_map=AsyncMock(return_value=False)
        bot.tilt=AsyncMock()
        bot.no_rush = False
        with patch.object(learned,'nightstand',return_value=True), patch.object(learned,'safe',return_value=None):
            with self.assertRaisesRegex(SystemExit,'nightstand'):  # (not this PC's own saved base: the test's)
                await bot.goto_safe()
        bot.tilt.assert_not_called()

    async def test_short_of_prompt(self):
        bot = object.__new__(farm.Bot)
        img = np.zeros((804,1430,3),np.uint8)
        short = (img,None,-134,(13.78,18.02))
        bot.face = AsyncMock(side_effect=[short,short]+[short]*20)
        bot.call = AsyncMock()
        bot.tilt = AsyncMock()
        self.assertFalse(await bot.align_nightstand((13.4,17.8),-133.1))
        bot.call.assert_awaited_once_with("hold_key", keys="w", seconds=0.12)

    async def test_left_of_cabinet_at_correct_depth(self):
        bot = object.__new__(farm.Bot)
        img = np.zeros((804,1430,3),np.uint8)
        bot.face = AsyncMock(side_effect=[(img,None,-134,(13.50,17.64)),
                                          (img,None,-133,(12.64,18.59))])
        bot.call = AsyncMock()
        bot.open_safe_here = AsyncMock(return_value=True)
        with patch.object(farm.prompt, "read", side_effect=[(None,None),("large_nightstand","open")]):
            self.assertTrue(await bot.align_nightstand((13.4,17.8),-133.1))
        bot.call.assert_awaited_once_with("hold_key", keys="d", seconds=0.17)
        bot.open_safe_here.assert_awaited_once()

    async def test_visual_correction_when_map_reads_centered(self):
        bot=object.__new__(farm.Bot)
        img=np.zeros((804,1430,3),np.uint8)
        bot.face=AsyncMock(return_value=(img,None,-134,(13.24,17.67)))
        bot.call=AsyncMock()
        bot.tilt=AsyncMock()
        bot.open_safe_here=AsyncMock()
        with patch.object(farm.prompt,'cabinet_right_of_aim',return_value=True):
            self.assertFalse(await bot.align_nightstand((13.4,17.8),-133.1))
        bot.call.assert_awaited_once_with("hold_key", keys="d", seconds=0.17)
        bot.open_safe_here.assert_not_awaited()

    def test_right_edge_at_close_range(self):
        import cv2
        import os
        edge = cv2.imread(os.path.join(farm.prompt.HERE, "templates", "nightstand_right_edge.png"))
        img = np.zeros((804,1430,3),np.uint8)
        for scale in (0.9, 1.0, 1.1):
            img.fill(0)
            ref = cv2.resize(edge,None,fx=scale,fy=scale)
            h,w = ref.shape[:2]
            img[365:365+h,925:925+w] = ref
            self.assertTrue(farm.prompt.cabinet_right_of_aim(img))
            self.assertNotEqual(farm.prompt.read(img), ("large_nightstand","open"))
        self.assertFalse(farm.prompt.cabinet_right_of_aim(img[:,::-1].copy()))
