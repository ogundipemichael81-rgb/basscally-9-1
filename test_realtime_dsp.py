"""Regression coverage for channel isolation, peak protection and live controls."""
import sys
import unittest
from pathlib import Path

import numpy as np
from scipy.signal import lfilter

sys.path.insert(0,str(Path(__file__).parent))
from monitor import BassSplit, Headphones, PeakGuard, RATE, ARRIVAL, WINDOWS_91


class RealtimeDSPTests(unittest.TestCase):
    def test_fft_bass_crossover_matches_direct_fir(self):
        x=np.random.default_rng(3).normal(0,.1,(4096,10))
        split=BassSplit()
        blocks=[split.process(block) for block in np.array_split(x,8)]
        delayed,low,high=(np.concatenate(parts) for parts in zip(*blocks))
        expected=lfilter(split.fir,[1],x,axis=0)
        expected[:,3]=lfilter(split.lfe_fir,[1],x[:,3])
        np.testing.assert_allclose(low,expected,atol=1e-12)
        np.testing.assert_allclose(high+low,delayed,atol=1e-12)

    def test_peak_guard_is_continuous_and_ceiling_safe(self):
        x=np.random.default_rng(7).normal(0,.8,(8192,2))
        a,b=PeakGuard(),PeakGuard()
        y=np.concatenate([a.process(block) for block in np.array_split(x,16)])
        np.testing.assert_allclose(y,b.process(x),atol=1e-12)
        self.assertLessEqual(np.max(abs(y)),a.ceiling+1e-10)

    def test_mode_changes_are_block_independent(self):
        x=np.random.default_rng(91).normal(0,.04,(8192,10))
        settings=(('surround',.85,0,1.5),('native',.9,2,3),
                  ('rear-high',.7,-1,1),('bypass',.85,0,0))
        def render(block_size):
            dsp=Headphones(*settings[0])
            outputs=[]
            for i,controls in enumerate(settings):
                dsp.configure(*controls)
                segment=x[i*2048:(i+1)*2048]
                outputs.extend(dsp.process(segment[j:j+block_size])
                               for j in range(0,len(segment),block_size))
            return np.concatenate(outputs)
        np.testing.assert_allclose(render(512),render(128),atol=1e-7,rtol=1e-6)

    def test_bypass_is_exact_after_common_delay(self):
        dsp=Headphones('bypass',.85,6,4)
        x=np.random.default_rng(12).uniform(-.99,.99,(8192,2))
        y=np.concatenate([dsp.process(block) for block in np.array_split(x,16)])
        delay=dsp.split.delay+ARRIVAL+dsp.guard.lookahead
        np.testing.assert_array_equal(y[delay:],x[:-delay])

    def test_native_speaker_kernels_are_independent(self):
        dsp=Headphones('native',.85,0,1.5)
        impulses={}
        for name in WINDOWS_91:
            if name=='LFE':
                continue
            impulse=dsp.filters['Native_'+name]
            early=impulse[:round(.01*RATE)]
            ratio=10*np.log10(np.sum(early[:,0]**2)/np.sum(early[:,1]**2))
            if name.startswith('L'):
                self.assertGreater(ratio,3,name)
            elif name.startswith('R'):
                self.assertLess(ratio,-3,name)
            else:
                self.assertAlmostEqual(ratio,0,delta=.1)
            impulses[name]=early/np.sqrt(np.sum(early**2))
            tail=impulse[round(.01*RATE):]
            self.assertGreater(np.sum(tail**2),np.sum(early**2)*.001,name)
        for side in ('L','R'):
            for first,second in ((side,side+'w'),(side+'w',side+'s'),(side+'s',side+'rs')):
                self.assertLess(abs(np.sum(impulses[first]*impulses[second])),.99,(first,second))

    def test_every_native_speaker_has_sub_weight_and_lfe_is_lowpassed(self):
        dsp=Headphones('native',.85,0,1.5)
        t=np.arange(RATE//4)/RATE
        tone=.025*np.sin(2*np.pi*60*t)
        levels={}
        for index,name in enumerate(WINDOWS_91):
            x=np.zeros((len(t),10))
            x[:,index]=tone
            y=np.concatenate([dsp.process(block) for block in np.array_split(x,24)])
            levels[name]=np.sqrt(np.mean(y[-2400:]**2))
        for name in WINDOWS_91:
            if name not in ('C','LFE'):
                self.assertAlmostEqual(levels[name]/levels['L'],1,delta=.08,msg=name)
        self.assertGreater(levels['LFE'],levels['L']*1.6)
        x=np.zeros((len(t),10))
        x[:,WINDOWS_91.index('L')]=tone
        x[:,WINDOWS_91.index('LFE')]=tone
        y=np.concatenate([dsp.process(block) for block in np.array_split(x,24)])
        self.assertAlmostEqual(np.sqrt(np.mean(y[-2400:]**2))/(levels['L']+levels['LFE']),1,delta=.03)
        x=np.zeros((len(t),10))
        x[:,WINDOWS_91.index('LFE')]=.025*np.sin(2*np.pi*500*t)
        y=np.concatenate([dsp.process(block) for block in np.array_split(x,24)])
        self.assertLess(np.sqrt(np.mean(y[-2400:]**2)),levels['LFE']*.12)


if __name__=='__main__':
    unittest.main()
