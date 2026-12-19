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
        with patch.object(learned,'nightstand',return_value=True):
            with self.assertRaisesRegex(SystemExit,'Nightstand'):
                await bot.goto_safe()
        bot.tilt.assert_not_called()
