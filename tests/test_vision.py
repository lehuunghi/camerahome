"""Regression coverage for low-contrast, slow movement at the detector's 3 fps."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'engine'))
import numpy as np
from vision import MotionDetector

class SlowMotionTests(unittest.TestCase):
    def ready(self):
        detector=MotionDetector();base=np.full((180,320,3),80,np.uint8)
        for _ in range(25):self.assertFalse(detector.feed(base)[0])
        return detector,base

    def test_slow_low_contrast_ir_object_is_not_lost_between_adjacent_frames(self):
        for contrast in (16,24):
            with self.subTest(contrast=contrast):
                detector,base=self.ready();hits=[]
                for i in range(24):
                    frame=base.copy();frame[60:90,70+i:90+i]=80+contrast
                    hits.append(detector.feed(frame)[0])
                self.assertTrue(any(hits[:9]),'must detect within three seconds')
                self.assertGreater(detector.metrics['motion_changed'],40)

    def test_ir_noise_and_brightness_changes_do_not_record(self):
        detector,base=self.ready();rng=np.random.default_rng(57)
        for i in range(120):
            level=80 if i<60 else 130
            frame=np.clip(level+rng.integers(-8,9,size=base.shape),0,255).astype(np.uint8)
            self.assertFalse(detector.feed(frame)[0])

    def test_single_flash_then_stationary_object_does_not_record(self):
        detector,base=self.ready();frame=base.copy();frame[60:90,70:90]=104
        detector.feed(frame)
        for _ in range(12):detector.feed(base)
        for _ in range(40):self.assertFalse(detector.feed(base)[0])
        # An object can trigger on entering, but cannot keep recording once still.
        for _ in range(8):detector.feed(frame)
        for _ in range(40):self.assertFalse(detector.feed(frame)[0])

    def test_clock_overlay_alone_does_not_record(self):
        import cv2
        detector=MotionDetector();base=np.full((180,320,3),80,np.uint8)
        initial=base.copy();cv2.putText(initial,'13:02:00',(3,10),cv2.FONT_HERSHEY_SIMPLEX,.28,(220,220,220),1)
        for _ in range(25):detector.feed(initial)
        for i in range(90):
            frame=base.copy();cv2.putText(frame,f'13:02:{i//3:02}',(3,10),cv2.FONT_HERSHEY_SIMPLEX,.28,(220,220,220),1)
            self.assertFalse(detector.feed(frame)[0])

if __name__=='__main__':unittest.main()
