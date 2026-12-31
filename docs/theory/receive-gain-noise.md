# Receive Gain and Noise Figure

The radar equation takes antenna gain and system noise figure as separate
inputs. In an active array the low-noise amplifiers sit inside the antenna, so
the same gain or loss can end up in both. This page says where each one goes.

## Where each term goes

| Term | Where it goes |
|------|---------------|
| Combining gain of the elements | Antenna gain. `g_peak_db` includes it |
| Taper loss | Antenna gain. `taper_type` sets it, and `g_peak_db` includes it |
| Gain and noise of the element LNA, phase shifter and attenuator | `trm.rx_chain`, or `rx_stages` |
| Dissipative loss of a beamformer behind the LNA | `feed_loss_db` with a `trm`. With your own `rx_stages`, a stage after the LNA and `feed_loss_db=0` |
| Dissipative loss of a passive feed, with no amplifier at the elements | `feed_loss_db`, one way. `RadarModel` charges it on transmit and on receive |
| The 1/N power split of the combiner | Nowhere. It is part of the combining gain |
| Receive loss between the radiators and the LNA | First stage of `trm.rx_chain` or `rx_stages`, with gain -L dB and noise figure L dB |
| Transmit loss between the amplifiers and the radiators | `system_loss_db` |
| Shared receiver and ADC noise | Later `rx_stages` |
| Sky and ground noise | `rx_noise_temp_k`, the antenna temperature |

[Feed Network Loss](../user-guide/architecture.md#feed-network-loss) covers the
beamformer cases in detail. `RadarModel` uses one gain for transmit and
receive, so a taper set on the array reduces both.

The noise figure and the antenna temperature combine as

$$
T_{sys} = T_{ant} + T_0 (F_{sys} - 1), \qquad T_0 = 290 \text{ K}
$$

`rx_noise_temp_k` is $T_{ant}$ alone. The receiver adds its own noise through
the noise figure.

A lossy part ahead of the LNA attenuates the signal and also radiates noise of
its own. `system_loss_db` covers only the attenuation, which is the whole effect
for an antenna at 290 K and too little for a colder one. With a 60 K antenna and
an LNA noise figure of 1 dB, 2 dB of loss ahead of the LNA costs 4.1 dB of SNR as
a stage and 2.0 dB in `system_loss_db`. A circulator or radome that both paths
cross goes in both places, once each, with its one-way loss.

## One channel for the whole array

A Friis cascade needs a two-port, and a receive array has $M$ inputs. The
equivalent-channel method follows Holzman [1], who reduces an active receive
array to a single two-port channel so that it can be cascaded with the receiver
and ADC and used in the radar equation. The array gain and noise factor below
are Eqs. 4 and 5 of [1], rederived there from Gatti et al. [2] with the input
power defined at each element.

Channel $m$ has gain $g_m$ and noise factor $f_m$, in linear units, from the
element to the input of a uniform $M$:1 combiner. The signals arrive in phase
and the noise is independent between channels. At the combiner output

$$
g_{array} = \frac{1}{M}\left(\sum_m \sqrt{g_m}\right)^2, \qquad
f_{array} = \frac{\sum_m g_m f_m}{\left(\sum_m \sqrt{g_m}\right)^2}
$$

Both include the combining gain, so $f_{array}$ is usually below 1 (a negative
noise figure in dB). The equivalent channel takes the combining gain out:

$$
g_{eq} = \frac{g_{array}}{M}, \qquad f_{eq} = M f_{array}
$$

It then cascades with the receiver and ADC in the usual way:

$$
f_{sys} = f_{eq} + \frac{f_{rx} - 1}{g_{eq}} + \frac{f_{adc} - 1}{g_{eq}\, g_{rx}}
$$

### With a taper

Channel gains that differ apply an amplitude taper with weights $\sqrt{g_m}$ and
efficiency

$$
\eta_t = \frac{\left(\sum_m \sqrt{g_m}\right)^2}{M \sum_m g_m}
$$

This package reports tapered gain, so it describes the channel by its averages:

$$
\bar g = \frac{1}{M}\sum_m g_m, \qquad
\bar f = \frac{\sum_m g_m f_m}{\sum_m g_m}
$$

The two descriptions are related by $g_{eq} = \eta_t\, \bar g$ and
$f_{eq} = \bar f / \eta_t$. Each goes with one form of the antenna gain:

| Antenna gain | Channel gain | Channel noise factor |
|--------------|--------------|----------------------|
| Tapered, $\eta_t D_{unif}$ (used here, `g_peak_db`) | $\bar g$ | $\bar f$ |
| Uniform, $D_{unif}$ | $g_{eq}$ | $f_{eq}$ |

Both rows give the same SNR in a radar equation whose noise is
$k T_0 B f_{sys}$, which is an antenna at 290 K. This package enters the antenna
temperature separately, and at other antenna temperatures only the first row is
exact. At 60 K, with 3 dB channels and a -30 dB Taylor taper, the second row
gives an SNR 0.72 dB lower. With equal channels $\eta_t = 1$ and the rows are
identical.

## Computing it

`array_equivalent_channel` returns both descriptions, plus the array values for
comparison with a measurement or a published figure. Here a -30 dB Taylor taper
is set by attenuators behind a 20 dB LNA:

```python
import numpy as np

from phased_array_systems.architecture import Architecture, ArrayConfig, RFChainConfig
from phased_array_systems.models.antenna import generate_taper_weights
from phased_array_systems.models.rf import array_equivalent_channel, friis_noise_figure

w = generate_taper_weights("taylor", 16, -30.0)
pad_db = -20 * np.log10(np.outer(w, w).ravel())  # attenuator setting per element

channels = [friis_noise_figure([(20.0, 3.0), (-pad, pad)]) for pad in pad_db]
ch = array_equivalent_channel(
    gains_db=[c["total_gain_db"] for c in channels],
    noise_figures_db=[c["total_nf_db"] for c in channels],
)

arch = Architecture(
    array=ArrayConfig(nx=16, ny=16, taper_type="taylor", taper_sll_db=-30.0),
    rf=RFChainConfig(
        tx_power_w_per_elem=10.0,
        feed_loss_db=0.0,
        rx_stages=[
            {
                "name": "array",
                "gain_db": ch["channel_gain_avg_db"],
                "nf_db": ch["channel_nf_avg_db"],
            },
            {"name": "receiver", "gain_db": 30.0, "nf_db": 8.0},
        ],
    ),
)
```

Any network of combiners can be handled this way once each element's path is
written as one gain and one noise figure relative to a uniform combiner.

A channel that has failed or been switched off lowers the array gain and still
adds noise. `g_peak_db` knows the configured taper but not the failures, so add the
rise in `taper_loss_db` over the healthy array to `system_loss_db`. With 64 of 256
elements of a uniform array failed, that is 1.25 dB. It covers receive only.

For the noise, it matters where the channel ends. If the combiner input sees a load, enter -80 dB of gain and an 80 dB noise figure. If the load is
ahead of an LNA that is still on, the LNA amplifies its noise, so cascade the two:
a 25 dB, 3 dB NF LNA gives -55 dB and 83 dB, and 28 dB more noise at the combiner.

### Assumptions

- Noise is independent between channels, and each element sees the same antenna
  temperature. Mutual coupling correlates the noise and changes the impedance the
  LNA sees with scan angle, and neither is modeled.
- Passive parts are at 290 K, so their noise figure equals their loss.
- The combining is analog. With digital beamforming, each channel has its own ADC
  noise ahead of the sum, so include the ADC in the channel.

## Attenuator tapers and LNA gain

An attenuator behind the LNA lowers the gain that later noise is divided by, so
a taper also raises the channel noise figure. For the taper above, a 3 dB LNA
and an 8 dB receiver:

| LNA gain | System NF, no taper | System NF, tapered | Rise |
|----------|---------------------|--------------------|------|
| 15 dB | 3.35 dB | 4.47 dB | 1.12 dB |
| 20 dB | 3.11 dB | 3.52 dB | 0.41 dB |
| 25 dB | 3.04 dB | 3.17 dB | 0.14 dB |
| 30 dB | 3.01 dB | 3.05 dB | 0.04 dB |

This comes on top of the 1.38 dB of taper loss in the antenna gain.
`evaluate_case` does not estimate it, because the configuration does not say
whether the taper is set by attenuators, by the combiner or digitally.

The attenuators belong after the LNA. Take four channels with a noise factor of
2, a 30 dB LNA and weights (0.5, 1, 1, 0.5). The output SNR is 1.8 times the
input SNR of one element with the 6 dB pads after the LNA, and 1.125 times with
them ahead of it, a difference of 2.0 dB.

## What a misplaced term costs

Measured with `evaluate_case` on a 16x16 array with a 25 dB, 3 dB NF LNA:

| Entry | Effect on SNR |
|-------|---------------|
| 3 dB beamformer loss as a stage after the LNA, ahead of a 10 dB NF receiver | -0.07 dB, the correct result |
| The same 3 dB in `feed_loss_db`, with your own `rx_stages` | -6.0 dB, as for a passive feed crossed twice |
| The 256:1 split entered as 24.1 dB of loss | -7.0 dB |
| $T_{sys}$ entered as `rx_noise_temp_k` (60 K sky, no receiver stage) | -2.6 dB |
| The array noise figure of -21 dB entered as a stage | Rejected. It would add 24 dB |

## References

1. E. L. Holzman, "Defining Active Array Receive Gain and Noise Figure for Use
   in the Radar Equation," 2026 IEEE International Phased Array Symposium,
   19-22 October 2026.
2. R. V. Gatti, M. Dionigi and R. Sorrentino, "Computation of gain, noise
   figure, and third-order intercept of active array antennas," *IEEE Trans.
   Antennas Propag.*, vol. 52, no. 11, pp. 3139-3143, Nov. 2004,
   doi: 10.1109/TAP.2004.835275.

## See Also

- [Radar Equation](radar-equation.md)
- [Link Budget Equations](link-budget-equations.md)
- [RF Cascade Models API](../api/models/rf.md)
