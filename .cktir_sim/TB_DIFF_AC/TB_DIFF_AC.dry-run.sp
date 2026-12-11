* CktIR generated SPICE netlist for TB_DIFF_AC

.model nmos nmos level=1 vto=0.45 kp=200u lambda=0.05
.model pmos pmos level=1 vto=-0.48 kp=80u lambda=0.05

.subckt DIFF_STAGE VDD VSS INP INM VBIAS OUT params: W_IN=20u L_IN=180n
  M1 N1 INM TAIL VSS nmos w={W_IN} l={L_IN}
  M2 OUT INP TAIL VSS nmos w={W_IN} l={L_IN}
  M3 N1 N1 VDD VDD pmos w=10u l=300n
  M4 OUT N1 VDD VDD pmos w=10u l=300n
  M5 TAIL VBIAS VSS VSS nmos w=30u l=500n m=2
  C1 OUT VSS 500f
.ends DIFF_STAGE

.param VCM=0.9
V_DD VDD 0 DC 1.8
V_SS VSS 0 DC 0
V_BIAS VBIAS 0 DC 0.65
V_CM VCM 0 DC {VCM}
V_INP INP VCM DC 0 AC 0.5
V_INM INM VCM DC 0 AC -0.5
X_DUT VDD VSS INP INM VBIAS OUT DIFF_STAGE W_IN=24u
.op
.ac dec 20 1 1G

.end
