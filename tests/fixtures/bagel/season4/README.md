Live 1920x1080 RGB-to-JPEG captures from 2026-12-08; Xbox background input. Source: D:/Temp/bagel-test-20261208/. UID area redacted. Captures are used for real OCR replay, not fabricated gameplay.

The `prepare-guide-*` and `prepare-assist-*` fixtures are from the December 9 live run at 1920×1080. They retain only the regions used to read the tutorial labels and verify the selected button in the automatic assistance prompt.

The December 14 `map-*.png` and `janus-*.png` fixtures preserve original coordinates on a black 1920×1080 canvas. They cover the station before and after controller focus, the new-level notice, the three visible map rows, difficulty changes, the two-page Janus guide and the preparation controls. `map-outskirts-normal` and `map-outskirts-prepare` show the same 12000 recommendation. The latter includes the equipment symbols that OCR may misread as `④`.

The adjacent `../preset-169-*.png` files contain only the panel and preparation regions used by `test_bagel_preset_replay.py`. The third card was applied in game and the displaced item was put back. The first two cards are tested with simulated input only. No run was started in this session.

`opening-map.npz` stores the header, tabs, back arrow and source geometry for `test_bagel_opening_map.py`. The controller reference comes from frame 102 of the sixth December 9 run. The keyboard references come from video A at 27 s and video B at 186 s. The scene at 1268 s in video B is a post-extraction transition with a map legend and must receive no input.

`empty-prepare.png` preserves the right side of frame 774 from the fourth December 9 run. The final check uses the ten empty slots, two inventory counts and the normal difficulty value. Tests simulate a later frame and changes to one slot.

`../prepare-storage-169.npz` stores packed 648×830 focus masks, action labels and backpack crops from December 15 at 1920×1080. `test_bagel_prepare_storage.py` combines them with the earlier preparation image. The nonempty count and the warehouse return footer are simulated. The live menu check ended with both containers empty and the equipment unchanged.
