"""Score every configuration in the suite, not only each family's best: the figures in docs/deflated-sharpe.md."""
import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from bloomadj import stats as st
from bloomadj.suite import COST, REGISTRY, SPLIT, START, BadInput, Costs, bench_returns, panel, risk_free, simulate
cut=pd.Timestamp(SPLIT)+pd.Timedelta(days=1); T=[]
for s in REGISTRY.values():
    p=panel(s.symbols); rf,_=risk_free(p.index); g=s.grid(); d=s.resolve(None)
    if d not in g: g.append(d)
    for q in g:
        try: res=simulate(s,p,q,Costs(trade_bps=COST),START,None,rf,s.fn(p,q))
        except BadInput: continue
        x=(res.returns-res.rf).iloc[1:]; T.append((s.name,q,x.loc[:SPLIT].to_numpy(),x.loc[cut:].to_numpy(),x.to_numpy()))
pool=[st.sharpe(t[2])/np.sqrt(252) for t in T]; D=[st.dsr(t[2],pool) for t in T]; H=[st.sharpe(t[3]) for t in T]; I=[p*252**.5 for p in pool]
bar=st.expected_max_sharpe(pool); i=int(np.nanargmax(D)); n=len(T[i][2])
print(len(T),'max DSR',T[i][0],T[i][1],round(D[i],3),'IS',round(I[i],2),'OOS',round(H[i],2)); print('count >.95',sum(d>.95 for d in D),'>.5',sum(d>.5 for d in D))
print('plain PSR>95%:',sum(st.psr(t[2])>.95 for t in T),'PSR of winner',round(st.psr(T[i][2]),3))
print('bar',round(bar*252**.5,3),'sd of trial sharpes',round(np.std(I,ddof=1),3),'n',n)
x=T[i][2]; from scipy.stats import skew,kurtosis; a,b=skew(x),kurtosis(x,fisher=False)
for sr in np.arange(.5,3,.01):
    v=sr/252**.5
    if (v-bar)*np.sqrt(n-1)/np.sqrt(1-a*v+(b-1)/4*v*v)>1.645: print('Sharpe needed',round(sr,2)); break
print('spearman IS/OOS',spearmanr(I,H)); spy=st.sharpe((lambda r:(r-risk_free(r.index)[0]/252))(bench_returns(panel(['SPY']).index).loc[cut:]).to_numpy()); print('spy oos',round(spy,3),'configs beating',sum(h>spy for h in H),'IS winners (top10) mean OOS',round(np.mean([H[k] for k in np.argsort(I)[-10:]]),2),'all mean OOS',round(np.mean(H),2))
print('full-sample DSR max', round(max(st.dsr(t[4],[st.sharpe(u[4])/252**.5 for u in T]) for t in T),3))
