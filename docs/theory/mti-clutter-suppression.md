# MTI Clutter Suppression

The clutter model computes how much clutter a geometry produces; it does not say
how much of it a radar can remove. That leaves the detection chain broken in the
middle. A ground-based L-band radar looking at wooded hills sees roughly 33 dB
more clutter than target, which the detection model scores as hopeless — yet
such radars work, because they filter clutter in Doppler. This page covers the
step that closes the gap:

$$
\text{clutter RCS} \;\rightarrow\; \boxed{\text{MTI improvement factor}}
\;\rightarrow\; \text{post-MTI SCNR} \;\rightarrow\; \text{detection}
$$

and, through SNR, on into [track accuracy](track-accuracy.md).

## Clutter spectrum

Clutter is modeled as a zero-mean Gaussian Doppler spectrum. The spread is a
property of the scatterers — wind-blown foliage, sea-surface motion — and
Skolnik notes it is frequency-independent when expressed as a velocity, so the
velocity form is the input:

$$
\sigma_c = \frac{2\sigma_v}{\lambda}, \qquad
\sigma_\omega = \frac{2\pi\sigma_c}{\mathrm{PRF}}
$$

The same hillside therefore produces a wider Doppler spectrum, and is harder to
cancel, at higher frequency. Only $\sigma_\omega$ — the spread relative to the
PRF — enters the canceller math.

The normalized autocorrelation of that spectrum (Richards FRSP Eq. 5.53, valid
for $\sigma_\omega \ll \pi$) is

$$
\rho_c[k] = e^{-(\sigma_\omega k)^2/2}
$$

## Binomial cancellers

The canceller is the $(N-1)$th-difference FIR filter with weights
$w_k = (-1)^k \binom{N-1}{k}$: $[1,-1]$ for two pulses, $[1,-2,1]$ for three.
The weights sum to zero, so stationary clutter is rejected exactly.

This package computes the improvement factor from the general quadratic form

$$
I = \frac{\sum_k w_k^2}{\sum_i \sum_j w_i w_j \, \rho_c[i-j]}
$$

rather than from tabulated closed forms. It reduces to them exactly — FRSP
Eq. (5.52) $I = 1/(1-\rho[1])$ for $N=2$, Eq. (5.54)
$I = 1/(1 - \frac{4}{3}\rho[1] + \frac{1}{3}\rho[2])$ for $N=3$ — and extends to
$N > 3$ where no closed form is tabulated.

Conditioning is the whole difficulty in that denominator, and until v0.15.0 the
package lost to it. Written literally, $\sum_i \sum_j w_i w_j \rho_c[i-j]$ is a
difference of terms of magnitude $\binom{2N-2}{N-1}$ whose true value is
$O(\sigma_\omega^{2N-2})$: at a 1 mm/s clutter spread the three-pulse residue is
$10^{-15}$ assembled from terms of magnitude 6, i.e. pure rounding noise, and for
$N \ge 4$ it goes negative and was reported to the user as an out-of-range input.
Two exact rearrangements fix it. For a narrow spectrum, expanding $\rho_c$ and
exchanging the sums gives

$$
\text{residue} = \sum_{m \ge N-1} \frac{(-1)^m}{m!}
    \left(\frac{\sigma_\omega^2}{2}\right)^m S_m,
\qquad S_m = \sum_d a_d\, d^{2m}
$$

over the weight autocorrelation $a_d = \sum_i w_i w_{i+d}$. An $N$-pulse binomial
canceller has an $(N-1)$-order zero at DC, so $S_m$ vanishes identically for every
$m < N-1$: the cancellation *is* those leading terms, and the series does not
compute them. For a wide spectrum, $\sum_d a_d = 0$ turns the sum into
$\sum_d a_d(\rho_c[d]-1)$, evaluated with `expm1`. The two branch at
$\sigma_\omega (N-1) = 2$ and are machine-accurate over $N = 2 \ldots 8$ and
$\sigma_\omega = 10^{-8} \ldots 5$.

The series also gives the small-spread limit

$$
I \to \frac{1}{(N-1)!} \left(\frac{2}{\sigma_\omega^2}\right)^{N-1}
$$

which is unbounded, and physically so: perfectly correlated clutter cancels
exactly. Real MTI does not: transmitter stability, phase noise and converter
dynamic range hold it to roughly 30-60 dB, none of which this model represents.
`RadarDetectionScenario.mti_improvement_limit_db` (default 60 dB) caps the applied
figure and `mti_improvement_limited` reports when it bit, so a study cannot
quietly bank 200 dB of subclutter visibility.

There is a floor as well, and it is numerical rather than physical. The response
at the target Doppler is *exactly* zero at zero Doppler and at every blind speed,
so the improvement factor is zero and its logarithm is $-\infty$. That is the correct
limit and an unusable metric, since it serializes as `-Infinity` and reaches the
track-accuracy chain as a zero linear SNR. Just outside the null the
attenuation is finite but runs to hundreds of dB, which breaks the track chain
the same way. The canceller may therefore take a target's SCNR no lower than
$\min(\mathrm{SCNR}_{\text{pre}} - 60\ \text{dB},\ -60\ \text{dB})$, where
$\mathrm{SCNR}_{\text{pre}}$ is the SCNR without the canceller, and the SCR
likewise (`MTI_IMPROVEMENT_FLOOR_DB`). This applies to every target, so the
metrics fall continuously to the floor as the velocity nears a blind speed, and
`mti_target_nulled` is set where the floor binds. The null itself is zero Doppler
or a blind speed to within `NULL_DOPPLER_TOLERANCE_RAD` (1e-9 rad). A known
velocity is never credited more than the Doppler-averaged figure, on either the
clutter or the thermal path.

`mti_n_pulse` is bounded at `MAX_VALIDATED_N_PULSE` (8). The residue evaluation
below is validated over $N = 2 \ldots 8$; the branch between its two forms is not
$N$-aware, and for much longer cancellers the wide-spectrum form cancels in turn
and reports a spurious out-of-range error. Real binomial cancellers are two to
four pulses, so the domain is bounded rather than the branch generalized.

### Improvement factor, not clutter attenuation

Three quantities are reported and they are not interchangeable:

| Quantity | Meaning |
|---|---|
| $G = \sum_k w_k^2$ | average signal gain over Doppler (FRSP p. 246) |
| $CA$ | clutter power ratio across the filter (FRSP Eq. 5.43) |
| $I = G \cdot CA$ | improvement in signal-to-clutter ratio (Levanon 1988) |

$I$ is what the detection budget consumes, because it accounts for both the
filter's gain on the target and its rejection of clutter. Quoting $CA$ alone
understates the benefit by $G$ — 3.0 dB for a two-pulse canceller, 7.8 dB for a
three-pulse.

The same applies to the *required* figure, which is why
`required_improvement_factor_db` is named for what it returns.
$(S/C)_\text{required} - (\sigma_t - \sigma_c)$ is a required improvement in
signal-to-clutter ratio, so it is judged against $I$. Until v0.15.0 it was called
`required_clutter_attenuation_db` and this page's worked table judged it against
$CA$, which puts the verdict a full $G$ out and can send a designer to a longer
canceller than the requirement needs. `examples/configs/radar_mti.yaml` had it
right all along, testing `mti_improvement_db >= 47.6`.

$G$ is the gain averaged over an unknown target Doppler. Where the target's
radial velocity is known, `mti_target_gain` gives $|H(\omega_d)|^2$, what the
filter does to *that* target, which is zero at the blind speeds below.

## Blind speeds

A target whose Doppler shift is a multiple of the PRF advances in phase by a
full cycle between pulses, is indistinguishable from stationary clutter, and is
cancelled with it:

$$
v_{blind} = \frac{n \cdot \mathrm{PRF} \cdot \lambda}{2}
$$

A single-PRF MTI is only usable where the anticipated target Doppler band sits
clear of these nulls, and the model now says so rather than leaving it to the
reader: `mti_blind_speed_ms` and `mti_unambiguous_range_m` are emitted whenever a
canceller is configured, so a requirement can test them. Setting
`target_radial_velocity_ms` goes further and credits the canceller its response
at the target Doppler in place of the average $G$, together with
`mti_target_near_blind`. Without it a target sitting exactly on a blind speed was
awarded the full improvement factor and reported $P_d \approx 1$ while the
canceller was nulling it along with the clutter. A target *at* a null (including
zero radial velocity, which is an ordinary crossing target rather than a corner
case) is held at the floor and flagged with `mti_target_nulled` rather than
reported as $-\infty$.

## Worked case: ARSR-3

An L-band air traffic control radar — 1.3 GHz, PRF 400 Hz, 2 µs pulse, 1.25°
azimuth beam, wooded-hill clutter at $\sigma^0 = -20$ dB, clutter velocity
spread 1.16 km/hr, 2 m² target at 30 nmi, 15 dB required S/C.

| Step | Value |
|---|---|
| Unambiguous range $c/2\mathrm{PRF}$ | 375 km |
| First blind speed | 46.1 m/s (400 Hz, clear of the 50–350 Hz target band) |
| Clutter cell area $R\theta_{az}(c\tau/2)$ | 3.64 × 10⁵ m² |
| Clutter RCS | 3637 m² = 35.6 dBsm |
| Required improvement $I_{req}$ | 15 − (3 − 35.6) = **47.6 dB** |
| $\sigma_c$, $\sigma_\omega$ | 2.79 Hz, 0.0438 rad |
| Two-pulse: $I$, $G$, $CA$ | **30.2 dB**, 3.0 dB, 27.2 dB: insufficient |
| Three-pulse: $I$, $G$, $CA$ | **57.3 dB**, 7.8 dB, 49.5 dB: sufficient |

The three-pulse canceller is the shortest binomial canceller that meets the
requirement on $I$, which is the comparison the detection chain makes. The
verdict happens to be the same on $CA$ for this case, because 47.6 dB falls
outside the 49.5–57.3 dB window where the two disagree; a 52 dB requirement
would have split them.

The canceller also costs pulses. An $N$-pulse canceller run over a dwell of
$n$ returns $n - N + 1$ outputs, so the integration budget is computed on
`n_pulses_effective` rather than on the full dwell: the ARSR-3 case integrates 8
of its 10 pulses, worth 0.70 dB. (Adjacent canceller outputs share noise, so the
true post-MTI gain is a little below this independent-sample figure; capturing
that needs the output covariance and is out of scope.) Every figure in this table is asserted in
`tests/test_radar_mti_oracles.py`, which also gives the clutter model its first
end-to-end worked case.

Running the same geometry through `evaluate_case` shows what the missing step
was worth: with no MTI the target is undetectable ($P_d = 0$), with a two-pulse
canceller it is detected.

## References

- Richards, *Fundamentals of Radar Signal Processing*: Eq. (5.43), p. 246,
  Eq. (5.53), Eqs. (5.52)/(5.54) p. 247.
- Skolnik, *Introduction to Radar Systems*, ch. 15.
- Levanon, *Radar Principles*, Wiley, 1988.
