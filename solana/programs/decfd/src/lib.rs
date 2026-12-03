//! DeCFD on-chain program: jobs, tasks, miner stakes, audits, slashing and payouts.
//!
//! The simulations run off-chain. The chain holds the money and the commitments:
//! a client escrows a job budget, every simulation task reserves a reward, miners stake to
//! join and commit to their results, a verifier re-runs a sample and slashes mismatches,
//! and settled tasks pay the miner. Mirrors orchestrator_py/network/ledger.py.
//!
//! Money is an SPL token chosen when a network is created (USDC on mainnet; a test mint with
//! the same 6 decimals on devnet). The program holds it in token accounts it controls:
//!
//! | Vault    | Seeds                 | Authority | Holds                         |
//! |----------|-----------------------|-----------|-------------------------------|
//! | treasury | "treasury", config    | config    | the treasury's share of slashes |
//! | stake    | "stake", miner        | miner     | one miner's stake             |
//! | escrow   | "escrow", job         | job       | one job's unspent budget      |
use anchor_lang::prelude::*;
use anchor_spl::token::{self, CloseAccount, Mint, Token, TokenAccount, Transfer};

// Solana Playground replaces this with the program's own id on the first build.
declare_id!("5ChZDUU3RrNuUBHUBfNgFhj44bNoq5VRQ7cTXwrLrQPC");

pub const MINER_ACTIVE: u8 = 0;
pub const MINER_BANNED: u8 = 1;

pub const TASK_OPEN: u8 = 0;
pub const TASK_SUBMITTED: u8 = 1;
pub const TASK_VERIFIED: u8 = 2;
pub const TASK_REJECTED: u8 = 3;
pub const TASK_FINALIZED: u8 = 4;
pub const TASK_CANCELLED: u8 = 5;

pub const JOB_OPEN: u8 = 0;
pub const JOB_CLOSED: u8 = 1;

pub const MAX_NAME_LEN: usize = 16;

#[program]
pub mod decfd {
    use super::*;

    /// Create a network instance: which token pays, who verifies, how much stake is required,
    /// how hard to slash. Also opens the treasury's token account.
    pub fn initialize(
        ctx: Context<Initialize>,
        network_id: u64,
        verifier: Pubkey,
        min_stake: u64,
        slash_bps: u16,
        verifier_share_bps: u16,
        challenge_window: i64,
    ) -> Result<()> {
        require!(slash_bps <= 10_000 && verifier_share_bps <= 10_000 && challenge_window >= 0,
                 DecfdError::BadParams);
        let c = &mut ctx.accounts.config;
        c.admin = ctx.accounts.admin.key();
        c.network_id = network_id;
        c.verifier = verifier;
        c.min_stake = min_stake;
        c.slash_bps = slash_bps;
        c.verifier_share_bps = verifier_share_bps;
        c.challenge_window = challenge_window;
        c.treasury = 0;
        c.bump = ctx.bumps.config;
        c.mint = ctx.accounts.mint.key();
        Ok(())
    }

    /// A miner joins the network by moving its stake into its own stake vault.
    pub fn register_miner(ctx: Context<RegisterMiner>, name: String, stake: u64) -> Result<()> {
        require!(name.len() <= MAX_NAME_LEN, DecfdError::NameTooLong);
        require!(stake >= ctx.accounts.config.min_stake, DecfdError::StakeTooLow);
        token::transfer(
            CpiContext::new(
                ctx.accounts.token_program.to_account_info(),
                Transfer {
                    from: ctx.accounts.authority_token.to_account_info(),
                    to: ctx.accounts.stake_vault.to_account_info(),
                    authority: ctx.accounts.authority.to_account_info(),
                },
            ),
            stake,
        )?;
        let m = &mut ctx.accounts.miner;
        m.config = ctx.accounts.config.key();
        m.authority = ctx.accounts.authority.key();
        m.stake = stake;
        m.earned = 0;
        m.slashed = 0;
        m.tasks = 0;
        m.caught = 0;
        m.status = MINER_ACTIVE;
        m.bump = ctx.bumps.miner;
        m.name = name;
        Ok(())
    }

    /// The client opens a job and moves its whole budget into the job's escrow.
    pub fn create_job(
        ctx: Context<CreateJob>,
        job_id: u64,
        budget: u64,
        reward: u64,
        binary_hash: [u8; 32],
        steps: u32,
        avg: u32,
    ) -> Result<()> {
        require!(reward > 0 && budget >= reward, DecfdError::BadParams);
        token::transfer(
            CpiContext::new(
                ctx.accounts.token_program.to_account_info(),
                Transfer {
                    from: ctx.accounts.client_token.to_account_info(),
                    to: ctx.accounts.escrow.to_account_info(),
                    authority: ctx.accounts.client.to_account_info(),
                },
            ),
            budget,
        )?;
        let j = &mut ctx.accounts.job;
        j.config = ctx.accounts.config.key();
        j.client = ctx.accounts.client.key();
        j.job_id = job_id;
        j.budget = budget;
        j.escrow = budget;
        j.reserved = 0;
        j.reward = reward;
        j.binary_hash = binary_hash;
        j.steps = steps;
        j.avg = avg;
        j.tasks = 0;
        j.status = JOB_OPEN;
        j.bump = ctx.bumps.job;
        Ok(())
    }

    /// One simulation task: the shape parameters, who should compute it, one reserved reward.
    pub fn create_task(
        ctx: Context<CreateTask>,
        index: u32,
        epoch: u32,
        params: [f64; 8],
        params_hash: [u8; 32],
        assigned: Pubkey,
    ) -> Result<()> {
        let j = &mut ctx.accounts.job;
        require!(j.status == JOB_OPEN, DecfdError::JobNotOpen);
        let free = j.escrow.checked_sub(j.reserved).ok_or(DecfdError::Overflow)?;
        require!(free >= j.reward, DecfdError::BudgetExhausted);
        j.reserved = j.reserved.checked_add(j.reward).ok_or(DecfdError::Overflow)?;
        j.tasks += 1;

        let t = &mut ctx.accounts.task;
        t.job = j.key();
        t.assigned = assigned;
        t.status = TASK_OPEN;
        t.index = index;
        t.epoch = epoch;
        t.params = params;
        t.params_hash = params_hash;
        t.reward = j.reward;
        t.miner = Pubkey::default();
        t.result = [0.0; 4];
        t.result_hash = [0; 32];
        t.submitted_at = 0;
        t.bump = ctx.bumps.task;
        Ok(())
    }

    /// The assigned miner publishes its result and the hash it commits to.
    pub fn submit_result(ctx: Context<SubmitResult>, result: [f64; 4], result_hash: [u8; 32]) -> Result<()> {
        let m = &mut ctx.accounts.miner;
        let t = &mut ctx.accounts.task;
        require!(t.status == TASK_OPEN, DecfdError::TaskNotOpen);
        require!(m.status == MINER_ACTIVE, DecfdError::MinerNotActive);
        let who = ctx.accounts.authority.key();
        require!(t.assigned == Pubkey::default() || t.assigned == who, DecfdError::NotAssigned);
        t.miner = who;
        t.result = result;
        t.result_hash = result_hash;
        t.status = TASK_SUBMITTED;
        t.submitted_at = Clock::get()?.unix_timestamp;
        m.tasks += 1;
        Ok(())
    }

    /// The verifier re-ran the task. Match: verified. Mismatch: slash the miner's stake (part to
    /// the verifier, the rest to the treasury) and release the task's reward back to the job.
    pub fn resolve_challenge(ctx: Context<ResolveChallenge>, verifier_hash: [u8; 32]) -> Result<()> {
        require!(ctx.accounts.task.status == TASK_SUBMITTED, DecfdError::TaskNotSubmitted);
        if verifier_hash == ctx.accounts.task.result_hash {
            ctx.accounts.task.status = TASK_VERIFIED;
            return Ok(());
        }

        let (slash_bps, share_bps, min_stake) = {
            let c = &ctx.accounts.config;
            (c.slash_bps, c.verifier_share_bps, c.min_stake)
        };
        let penalty = (ctx.accounts.miner.stake as u128 * slash_bps as u128 / 10_000) as u64;
        let to_verifier = (penalty as u128 * share_bps as u128 / 10_000) as u64;
        let to_treasury = penalty - to_verifier;

        // The stake vault belongs to the miner account, which signs with its seeds
        let config_key = ctx.accounts.config.key();
        let miner_wallet = ctx.accounts.task.miner;
        let bump = [ctx.accounts.miner.bump];
        let seeds: &[&[u8]] = &[b"miner", config_key.as_ref(), miner_wallet.as_ref(), &bump];
        let vault_authority = ctx.accounts.miner.to_account_info();
        pay(&ctx.accounts.token_program, &ctx.accounts.stake_vault, &ctx.accounts.verifier_token,
            &vault_authority, seeds, to_verifier)?;
        pay(&ctx.accounts.token_program, &ctx.accounts.stake_vault, &ctx.accounts.treasury,
            &vault_authority, seeds, to_treasury)?;

        let m = &mut ctx.accounts.miner;
        m.stake -= penalty;
        m.slashed += penalty;
        m.caught += 1;
        if m.stake < min_stake {
            m.status = MINER_BANNED;
        }
        let banned = m.status == MINER_BANNED;
        let c = &mut ctx.accounts.config;
        c.treasury += to_treasury;
        let reward = ctx.accounts.task.reward;
        let j = &mut ctx.accounts.job;
        j.reserved = j.reserved.checked_sub(reward).ok_or(DecfdError::Overflow)?;
        ctx.accounts.task.status = TASK_REJECTED;
        msg!("slashed {} token units ({} to the verifier), banned: {}", penalty, to_verifier, banned);
        Ok(())
    }

    /// Pay a task from the job's escrow: anyone may call it once the task is verified or its
    /// challenge window has passed.
    pub fn settle_task(ctx: Context<SettleTask>) -> Result<()> {
        let now = Clock::get()?.unix_timestamp;
        let (status, submitted_at, reward) = {
            let t = &ctx.accounts.task;
            (t.status, t.submitted_at, t.reward)
        };
        let window_over = status == TASK_SUBMITTED && now >= submitted_at + ctx.accounts.config.challenge_window;
        require!(status == TASK_VERIFIED || window_over, DecfdError::NotSettleable);

        let config_key = ctx.accounts.config.key();
        let job_id = ctx.accounts.job.job_id.to_le_bytes();
        let bump = [ctx.accounts.job.bump];
        let seeds: &[&[u8]] = &[b"job", config_key.as_ref(), &job_id, &bump];
        let job_info = ctx.accounts.job.to_account_info();
        pay(&ctx.accounts.token_program, &ctx.accounts.escrow, &ctx.accounts.miner_token,
            &job_info, seeds, reward)?;

        let j = &mut ctx.accounts.job;
        j.escrow = j.escrow.checked_sub(reward).ok_or(DecfdError::Overflow)?;
        j.reserved = j.reserved.checked_sub(reward).ok_or(DecfdError::Overflow)?;
        ctx.accounts.miner.earned += reward;
        ctx.accounts.task.status = TASK_FINALIZED;
        Ok(())
    }

    /// The client withdraws a task nobody computed (e.g. a remote miner went offline).
    pub fn cancel_task(ctx: Context<CancelTask>) -> Result<()> {
        let t = &mut ctx.accounts.task;
        require!(t.status == TASK_OPEN, DecfdError::TaskNotOpen);
        let j = &mut ctx.accounts.job;
        j.reserved = j.reserved.checked_sub(t.reward).ok_or(DecfdError::Overflow)?;
        t.status = TASK_CANCELLED;
        Ok(())
    }

    /// End of the run: what is left in the escrow returns to the client, and the escrow account
    /// is closed (its rent goes back to the client too).
    pub fn close_job(ctx: Context<CloseJob>) -> Result<()> {
        require!(ctx.accounts.job.status == JOB_OPEN, DecfdError::JobNotOpen);
        require!(ctx.accounts.job.reserved == 0, DecfdError::UnsettledTasks);

        let config_key = ctx.accounts.job.config;
        let job_id = ctx.accounts.job.job_id.to_le_bytes();
        let bump = [ctx.accounts.job.bump];
        let seeds: &[&[u8]] = &[b"job", config_key.as_ref(), &job_id, &bump];
        let job_info = ctx.accounts.job.to_account_info();
        let refund = ctx.accounts.escrow.amount;
        pay(&ctx.accounts.token_program, &ctx.accounts.escrow, &ctx.accounts.client_token,
            &job_info, seeds, refund)?;
        token::close_account(CpiContext::new_with_signer(
            ctx.accounts.token_program.to_account_info(),
            CloseAccount {
                account: ctx.accounts.escrow.to_account_info(),
                destination: ctx.accounts.client.to_account_info(),
                authority: job_info,
            },
            &[seeds],
        ))?;

        let j = &mut ctx.accounts.job;
        j.escrow = 0;
        j.status = JOB_CLOSED;
        Ok(())
    }
}

/// Move tokens out of a vault the program controls; `seeds` sign for the vault's authority.
fn pay<'info>(
    token_program: &Program<'info, Token>,
    from: &Account<'info, TokenAccount>,
    to: &Account<'info, TokenAccount>,
    authority: &AccountInfo<'info>,
    seeds: &[&[u8]],
    amount: u64,
) -> Result<()> {
    if amount == 0 {
        return Ok(());
    }
    token::transfer(
        CpiContext::new_with_signer(
            token_program.to_account_info(),
            Transfer { from: from.to_account_info(), to: to.to_account_info(), authority: authority.clone() },
            &[seeds],
        ),
        amount,
    )
}

// ---------------------------------------------------------------------------------- accounts

#[account]
#[derive(InitSpace)]
pub struct Config {
    pub admin: Pubkey,
    pub verifier: Pubkey,
    pub network_id: u64,
    pub min_stake: u64,
    pub challenge_window: i64,
    pub treasury: u64,
    pub slash_bps: u16,
    pub verifier_share_bps: u16,
    pub bump: u8,
    pub mint: Pubkey,         // the token everything is paid in (appended: earlier offsets unchanged)
}

#[account]
#[derive(InitSpace)]
pub struct Miner {
    pub config: Pubkey,
    pub authority: Pubkey,
    pub stake: u64,
    pub earned: u64,
    pub slashed: u64,
    pub tasks: u32,
    pub caught: u32,
    pub status: u8,
    pub bump: u8,
    #[max_len(16)]
    pub name: String,
}

#[account]
#[derive(InitSpace)]
pub struct Job {
    pub config: Pubkey,
    pub client: Pubkey,
    pub job_id: u64,
    pub budget: u64,
    pub escrow: u64,
    pub reserved: u64,
    pub reward: u64,
    pub binary_hash: [u8; 32],
    pub steps: u32,
    pub avg: u32,
    pub tasks: u32,
    pub status: u8,
    pub bump: u8,
}

/// Fixed layout (no strings), so miners can filter tasks by job, assignee and status.
#[account]
#[derive(InitSpace)]
pub struct Task {
    pub job: Pubkey,          // offset 8
    pub assigned: Pubkey,     // offset 40
    pub status: u8,           // offset 72
    pub index: u32,
    pub epoch: u32,
    pub params: [f64; 8],     // L, t0..t4, alpha, camber
    pub params_hash: [u8; 32],
    pub reward: u64,
    pub miner: Pubkey,
    pub result: [f64; 4],     // fx, fy, cd, cl
    pub result_hash: [u8; 32],
    pub submitted_at: i64,
    pub bump: u8,
}

// ---------------------------------------------------------------------------------- contexts

#[derive(Accounts)]
#[instruction(network_id: u64)]
pub struct Initialize<'info> {
    #[account(init, payer = admin, space = 8 + Config::INIT_SPACE,
              seeds = [b"config", admin.key().as_ref(), &network_id.to_le_bytes()], bump)]
    pub config: Account<'info, Config>,
    pub mint: Account<'info, Mint>,
    #[account(init, payer = admin, seeds = [b"treasury", config.key().as_ref()], bump,
              token::mint = mint, token::authority = config)]
    pub treasury: Account<'info, TokenAccount>,
    #[account(mut)]
    pub admin: Signer<'info>,
    pub system_program: Program<'info, System>,
    pub token_program: Program<'info, Token>,
}

#[derive(Accounts)]
pub struct RegisterMiner<'info> {
    #[account(has_one = mint)]
    pub config: Account<'info, Config>,
    pub mint: Account<'info, Mint>,
    #[account(init, payer = authority, space = 8 + Miner::INIT_SPACE,
              seeds = [b"miner", config.key().as_ref(), authority.key().as_ref()], bump)]
    pub miner: Account<'info, Miner>,
    #[account(init, payer = authority, seeds = [b"stake", miner.key().as_ref()], bump,
              token::mint = mint, token::authority = miner)]
    pub stake_vault: Account<'info, TokenAccount>,
    #[account(mut, token::mint = mint, token::authority = authority)]
    pub authority_token: Account<'info, TokenAccount>,
    #[account(mut)]
    pub authority: Signer<'info>,
    pub system_program: Program<'info, System>,
    pub token_program: Program<'info, Token>,
}

#[derive(Accounts)]
#[instruction(job_id: u64)]
pub struct CreateJob<'info> {
    #[account(has_one = mint)]
    pub config: Account<'info, Config>,
    pub mint: Account<'info, Mint>,
    #[account(init, payer = client, space = 8 + Job::INIT_SPACE,
              seeds = [b"job", config.key().as_ref(), &job_id.to_le_bytes()], bump)]
    pub job: Account<'info, Job>,
    #[account(init, payer = client, seeds = [b"escrow", job.key().as_ref()], bump,
              token::mint = mint, token::authority = job)]
    pub escrow: Account<'info, TokenAccount>,
    #[account(mut, token::mint = mint, token::authority = client)]
    pub client_token: Account<'info, TokenAccount>,
    #[account(mut)]
    pub client: Signer<'info>,
    pub system_program: Program<'info, System>,
    pub token_program: Program<'info, Token>,
}

#[derive(Accounts)]
#[instruction(index: u32)]
pub struct CreateTask<'info> {
    #[account(mut, has_one = client)]
    pub job: Account<'info, Job>,
    #[account(init, payer = client, space = 8 + Task::INIT_SPACE,
              seeds = [b"task", job.key().as_ref(), &index.to_le_bytes()], bump)]
    pub task: Account<'info, Task>,
    #[account(mut)]
    pub client: Signer<'info>,
    pub system_program: Program<'info, System>,
}

#[derive(Accounts)]
pub struct SubmitResult<'info> {
    pub config: Account<'info, Config>,
    #[account(has_one = config)]
    pub job: Account<'info, Job>,
    #[account(mut, has_one = job)]
    pub task: Account<'info, Task>,
    #[account(mut, has_one = config,
              seeds = [b"miner", config.key().as_ref(), authority.key().as_ref()], bump = miner.bump)]
    pub miner: Account<'info, Miner>,
    pub authority: Signer<'info>,
}

#[derive(Accounts)]
pub struct ResolveChallenge<'info> {
    #[account(mut, has_one = verifier)]
    pub config: Account<'info, Config>,
    #[account(mut, has_one = config)]
    pub job: Account<'info, Job>,
    #[account(mut, has_one = job)]
    pub task: Account<'info, Task>,
    #[account(mut, seeds = [b"miner", config.key().as_ref(), task.miner.as_ref()], bump = miner.bump)]
    pub miner: Account<'info, Miner>,
    #[account(mut, seeds = [b"stake", miner.key().as_ref()], bump)]
    pub stake_vault: Account<'info, TokenAccount>,
    #[account(mut, token::mint = config.mint, token::authority = verifier)]
    pub verifier_token: Account<'info, TokenAccount>,
    #[account(mut, seeds = [b"treasury", config.key().as_ref()], bump)]
    pub treasury: Account<'info, TokenAccount>,
    #[account(mut)]
    pub verifier: Signer<'info>,
    pub token_program: Program<'info, Token>,
}

#[derive(Accounts)]
pub struct SettleTask<'info> {
    pub config: Account<'info, Config>,
    #[account(mut, has_one = config)]
    pub job: Account<'info, Job>,
    #[account(mut, has_one = job)]
    pub task: Account<'info, Task>,
    #[account(mut, seeds = [b"miner", config.key().as_ref(), task.miner.as_ref()], bump = miner.bump)]
    pub miner: Account<'info, Miner>,
    #[account(mut, seeds = [b"escrow", job.key().as_ref()], bump)]
    pub escrow: Account<'info, TokenAccount>,
    /// The reward goes to a token account of the wallet that submitted the task.
    #[account(mut, token::mint = config.mint, token::authority = task.miner)]
    pub miner_token: Account<'info, TokenAccount>,
    pub cranker: Signer<'info>,
    pub token_program: Program<'info, Token>,
}

#[derive(Accounts)]
pub struct CancelTask<'info> {
    #[account(mut, has_one = client)]
    pub job: Account<'info, Job>,
    #[account(mut, has_one = job)]
    pub task: Account<'info, Task>,
    pub client: Signer<'info>,
}

#[derive(Accounts)]
pub struct CloseJob<'info> {
    #[account(mut, has_one = client)]
    pub job: Account<'info, Job>,
    #[account(mut, seeds = [b"escrow", job.key().as_ref()], bump)]
    pub escrow: Account<'info, TokenAccount>,
    #[account(mut, token::mint = escrow.mint, token::authority = client)]
    pub client_token: Account<'info, TokenAccount>,
    #[account(mut)]
    pub client: Signer<'info>,
    pub token_program: Program<'info, Token>,
}

#[error_code]
pub enum DecfdError {
    #[msg("Invalid parameters")]
    BadParams,
    #[msg("Stake is below the network minimum")]
    StakeTooLow,
    #[msg("Miner name is longer than 16 bytes")]
    NameTooLong,
    #[msg("Job is not open")]
    JobNotOpen,
    #[msg("Job budget is exhausted")]
    BudgetExhausted,
    #[msg("Task is not open")]
    TaskNotOpen,
    #[msg("Task is not in the submitted state")]
    TaskNotSubmitted,
    #[msg("Task is neither verified nor past its challenge window")]
    NotSettleable,
    #[msg("Miner is not active")]
    MinerNotActive,
    #[msg("Task is assigned to another miner")]
    NotAssigned,
    #[msg("Job still has unsettled tasks")]
    UnsettledTasks,
    #[msg("Arithmetic overflow")]
    Overflow,
}
