"""Plot results.tsv to sma_launch_sparams.png."""
import csv
from pathlib import Path
import numpy as np, matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as plt
plt.rcParams.update({'font.family':'Helvetica Neue','font.size':11,'text.color':'#191919','axes.labelcolor':'#666','xtick.color':'#666','ytick.color':'#666'})
H=Path(__file__).parent; R={}
for q in csv.DictReader(open(H/'results.tsv'),delimiter='\t'): R.setdefault(q['run'],[]).append([float(q[k]) for k in('f_GHz','refl_re','refl_im','trans_re','trans_im')])
V=[('original_fine','Original launch','#257de0'),('proposal_fine','First proposal (In1+In2 cut, taper kept)','#f47230'),('committed_fine','Committed launch (In1 cut, no taper)','#00b894')]
fig,ax=plt.subplots(1,2,figsize=(12.5,5.6),dpi=160)
lab={0:{},1:{}}
for v,n,c in V:
    q=np.array(R[v]).T; f=q[0]; s=(q[1]+1j*q[2],q[3]+1j*q[4]); m=(f>.99)&(f<7.01); i=np.argmin(abs(f-5.8))
    for k in(0,1):
        y=20*np.log10(abs(s[k])); ax[k].plot(f[m],y[m],color=c,lw=2,label=n,solid_capstyle='round')
        ax[k].plot(f[i],y[i],'o',ms=8,color=c,mec='white',mew=2,zorder=5); lab[k][v]=y[i]
for k,(t,s) in enumerate((('Reflection, S11','Lower is better'),('Transmission, S21','Closer to 0 is better; includes about 11 mm of trace'))):
    a=ax[k]; a.set_title(t,loc='left',fontsize=13,fontweight='bold',pad=24); a.text(0,1.025,s,transform=a.transAxes,color='#666',fontsize=10)
    a.axvline(5.8,color='#666',lw=1,ls=(0,(3,3)),zorder=0); a.grid(axis='y',color='#e8e8e8',lw=.8); a.set_axisbelow(True)
    a.spines[['top','right','left']].set_visible(False); a.spines['bottom'].set_color('#bbb'); a.tick_params(length=0)
    a.set_xlim(1,7); a.set_xlabel('Frequency (GHz)'); a.set_ylabel('dB')
ax[0].set_ylim(-45,0); ax[1].set_ylim(-4.5,.1)
off={0:{'original_fine':-3,'proposal_fine':2.2,'committed_fine':2.2},1:{'original_fine':.22,'proposal_fine':-.24,'committed_fine':.12}}
for k in(0,1):
    for v,y in lab[k].items(): ax[k].text(5.9 if not(k==1 and v=='committed_fine') else 5.9,y+off[k][v],f'{y:.1f}' if k==0 else f'{y:.2f}',va='center',fontsize=10.5,fontweight='bold')
ax[0].text(5.74,-43.6,'5.8 GHz',ha='right',color='#666',fontsize=10); ax[1].text(5.74,-4.37,'5.8 GHz',ha='right',color='#666',fontsize=10)
h,l=ax[0].get_legend_handles_labels(); fig.legend(h,l,loc='upper left',bbox_to_anchor=(.05,.925),ncol=3,frameon=False,fontsize=11,handlelength=1.6)
fig.text(.056,.955,'Simulated J4 SMA launch',fontsize=16,fontweight='bold')
fig.text(.056,.015,'openEMS v0.37.0-50-g1d710c2, fine mesh. Lossless copper, no solder mask. Simulation only, not measured.',color='#666',fontsize=9.5)
fig.subplots_adjust(left=.06,right=.985,top=.74,bottom=.14,wspace=.15); fig.savefig(H/'sma_launch_sparams.png')
